"""Real three-engine GUI/Queue gate using only self-owned local content."""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from verify_bt_dependency import Child


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True)
    parser.add_argument("--host")
    args = parser.parse_args()
    if not args.id.isalnum():
        raise ValueError("Alphanumeric fresh run ID required")
    work = ROOT / ".cache/btux" / args.id
    work.mkdir()
    temp = work / "temp"; temp.mkdir()
    (work / "downloads").mkdir()
    native = ROOT / ".cache/bt2a/venv/Scripts/python.exe"
    env = dict(os.environ)
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONPYCACHEPREFIX"):
        env.pop(key, None)
    env.update(TEMP=str(temp), TMP=str(temp), PYTHONNOUSERSITE="1")
    fixture = Child([str(native), "-B", str(ROOT / "scripts/btux_fixture.py"), "--root", str(work / "fixture")], ROOT, env)
    fixture.process.stdin.reconfigure(newline="\n")
    backends, scenes, samples, events, checks, warnings = [], [], [], [], [], []
    native_samples = {}
    video_handles = {}
    result = {"status": "RUNNING", "public_network": "NOT_EXECUTED; FIELD_VALIDATION=PARTIAL"}
    app = None
    def save():
        (work / "result.json").write_text(json.dumps({**result, "checks": checks, "samples": samples,
            "events": events, "qml_warnings": warnings}, indent=2), encoding="utf-8")
    save()
    try:
        fixture.process.stdin.write("GO\n"); fixture.process.stdin.flush()
        demo = fixture.until(lambda e: e["event"] == "ready", timeout=90)
        os.environ.update(MEDIADOCK_DATA_DIR=str(work / "data"), TEMP=str(temp), TMP=str(temp),
            QT_QPA_PLATFORM="offscreen", QT_QUICK_CONTROLS_STYLE="Basic", MEDIADOCK_PROJECT_ROOT=str(ROOT))
        if args.host:
            os.environ["MEDIADOCK_BT_HOST"] = str(Path(args.host).resolve())
            os.environ.pop("MEDIADOCK_BT_PYTHON", None)
        else:
            os.environ["MEDIADOCK_BT_PYTHON"] = str(native)
            os.environ.pop("MEDIADOCK_BT_HOST", None)
        from PySide6.QtCore import QUrl
        from PySide6.QtQml import QQmlApplicationEngine
        from PySide6.QtWidgets import QApplication
        from mediadock.ui.backend import AppBackend
        from mediadock.app import dispose_qml_engine
        app = QApplication.instance() or QApplication([])
        def until(predicate, timeout=35):
            deadline = time.monotonic()+timeout
            while time.monotonic() < deadline:
                app.processEvents()
                if predicate(): return
                time.sleep(.005)
            raise TimeoutError("Source GUI gate deadline")
        def opened():
            backend = AppBackend(); backends.append(backend)
            for name in ("_startup_diagnostics_timer", "_startup_update_timer", "_proxy_timer"):
                getattr(backend, name).stop()
            backend._tool_updates.savePreferences(False, False, "daily", "stable")
            # Own isolated test settings only. No user cookie/network is read.
            backend._settings_model.network.sleep_requests = 0
            backend._settings_model.network.sleep_interval_min = 0
            backend._settings_model.network.sleep_interval_max = 0
            backend._settings_service.save_model(backend._settings_model)
            scene = QQmlApplicationEngine(); scenes.append(scene)
            scene.warnings.connect(lambda values: warnings.extend(v.toString() for v in values))
            scene.setInitialProperties({"backend": backend})
            scene.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
            assert scene.rootObjects()
            for name in ("_startup_diagnostics_timer", "_startup_update_timer", "_proxy_timer"):
                getattr(backend, name).stop()
            return backend
        backend = opened()
        policy = {**backend.concurrencySettings, "mode": "independent", "bt": 3, "file": 2, "video": 1,
                  "rotation": True, "rotation_seconds": 120}
        assert backend.saveConcurrency(policy, True)
        controller = backend.btController
        def native_progress(token, kind, value):
            if kind == "progress" and controller.attempts.get(token.task) is token and not token.stop.is_set():
                native_samples[token.task] = {"attempt": token.attempt, "payload": value["payload"],
                    "payload_upload": value["payload_upload"], "tracker_revision": value["tracker_revision"],
                    "trackers": deepcopy(value["trackers"])}
        controller.eventReady.connect(native_progress)
        queue = backend._queue
        queue.subscribe(lambda event, task: events.append({"at": time.monotonic(), "event": event,
            "id": task["id"], "status": task["status"], "bytes": task["downloaded_bytes"],
            "phase": task["raw_options"].get("bt", {}).get("phase"), "wait": task.get("wait_reason")}))
        bt_ids = []
        service = backend.btImports
        for number, record in enumerate([demo["peerless"], *demo["seasons"]]):
            if number == 1:
                assert service.importText(demo["base"]+"/redirect", True)
                until(lambda: not service.busy)
                item = service.items[0]
                assert item["state"] == "ready", item
                assert len(queue.tasks) == number and not controller.attempts
                assert service.selectEntry(item["id"])
                checks.append({"remote_redirect_suffixless_native_preview": "PASS", "tasks_before_selection": number})
            elif number == 3:
                assert "x.pe=" not in record["magnet"]
                controller.readSource(record["magnet"], "loopback")
                until(lambda: not controller.busy, timeout=70)
                assert controller.previewDiagnostics["metadata_received_ms"] is not None
                assert not controller.attempts and len(queue.tasks) == number
                checks.append({"fresh_magnet_metadata": "PASS", "diagnostics": dict(controller.previewDiagnostics)})
            else:
                controller.readSource(record["path"], "loopback")
                until(lambda: not controller.busy)
            assert controller.ready, controller.message
            assert digest(record["path"]) == record["metainfo_sha256"]
            assert controller.preview["hashes"]["v1"] == record["info_hash"]
            assert controller.enqueue(str(work / "downloads"), False, 65536, 32768)
            until(lambda: not controller.creating)
            bt_ids.append(queue.tasks[-1]["id"])
            service.cancelBatch()
        # URL import parses native metainfo without starting a payload Task.
        assert service.importText(demo["base"]+"/redirect", True)
        until(lambda: not service.busy)
        item = service.items[0]
        # This identity is deliberately already queued; native preview remains
        # zero-payload and reports the duplicate instead of a second writer.
        assert item["state"] == "error" and len(queue.tasks) == 4
        service.cancelBatch()
        assert service.fetchSource(demo["base"]+"/trackers.txt")
        until(lambda: not service.busy)
        assert {key: service.sourcePreview[key] for key in ("valid", "duplicate", "invalid", "unavailable")} == {"valid": 1, "duplicate": 1, "invalid": 0, "unavailable": 0}
        assert service.saveSource()
        chosen = bt_ids[1]
        original = deepcopy(queue.get_task(chosen)["raw_options"]["bt"]["trackers"])
        assert controller.editTracker(chosen, "add", "", demo["tracker"]+"?owned=secondary")
        assert not controller.attempts
        assert backend.addFileDownloads(demo["base"]+"/ordinary.bin", str(work / "http"), "first.bin", 1, False, False)
        assert backend.addFileDownloads(demo["base"]+"/ordinary.bin", str(work / "http"), "second.bin", 1, False, False)
        backend.addDownload(demo["base"]+"/media.mp4", False, "原始最高", "mp4", str(work / "video"), True, "direct", "")
        assert len(queue.tasks) == 7
        queue.pump()
        from bt_demo import process_handle
        began = time.monotonic()
        yielded = False
        paused_health = False
        resumed_tracker_confirmed = False
        original_attempt = None
        last_sample = 0
        deadline = began+500
        while time.monotonic() < deadline:
            app.processEvents()
            now = time.monotonic()
            tasks = queue.tasks
            for downloader in backend._coordinator._downloads.values():
                pid = downloader._process.process_id
                if pid and pid not in video_handles:
                    video_handles[pid] = process_handle(pid)
            failed = [task for task in tasks if task["status"] == "failed"]
            assert not failed, [(t["id"], t["error_code"], t["error_message"]) for t in failed]
            usage = queue.category_usage()
            assert usage["bt"] <= 3 and usage["file"] <= 2 and usage["video"] <= 1
            if now-last_sample >= .5:
                samples.append({"at": now, "usage": usage, "bytes": {t["id"]: t["downloaded_bytes"] for t in tasks},
                    "bt_native": deepcopy(native_samples),
                    "phase": {t["id"]: t["raw_options"].get("bt", {}).get("phase") for t in tasks}})
                last_sample = now
                save()
            if not paused_health and queue.get_task(chosen)["downloaded_bytes"] > 1024**2:
                config = queue.get_task(chosen)["raw_options"]["bt"]["trackers"]
                if config["applied_revision"] != config["revision"]:
                    continue
                assert controller.announceTrackers(chosen)
                assert controller.announceTrackers(chosen)
                assert controller.editTracker(chosen, "delete", original["effective"][0]["id"], "")
                until(lambda: queue.get_task(chosen)["raw_options"]["bt"]["trackers"]["applied_revision"] == 2)
                queue.pause(chosen)
                until(lambda: chosen not in queue.running_ids)
                assert queue.get_task(chosen)["raw_options"]["bt"]["resume_generation"] > 0
                config = queue.get_task(chosen)["raw_options"]["bt"]["trackers"]
                assert len(config["effective"]) == 1
                original_attempt = queue.get_task(chosen)["raw_options"]["bt"]["attempt"]
                queue.resume(chosen)
                paused_health = True
            frame = native_samples.get(chosen)
            if paused_health and not resumed_tracker_confirmed and frame and frame["attempt"] > original_attempt and frame["tracker_revision"] == 2:
                assert original["effective"][0]["id"] not in {row["id"] for row in frame["trackers"]}
                resumed_tracker_confirmed = True
                checks.append({"tracker_native_ack_pause_resume": True, "revision": 2, "task": chosen,
                               "resumed_native_frame": deepcopy(frame)})
            if not yielded and any(e["event"] == "yielded" and e["id"] == bt_ids[0] for e in events):
                yielded = True
                task = queue.get_task(bt_ids[0])
                assert time.monotonic()-began >= 120
                assert task["status"] == "pending" and task["downloaded_bytes"] == 0
                assert bt_ids[0] not in queue.running_ids
                queue.pause(bt_ids[0])
                checks.append({"rotation_confirmed": True, "elapsed": now-began,
                    "checkpoint": task["raw_options"]["bt"].get("resume_generation"), "user_pause_overrides": True})
            healthy = [t for t in tasks if t["id"] != bt_ids[0]]
            if yielded and resumed_tracker_confirmed and all(t["status"] == "completed" for t in healthy):
                break
            time.sleep(.005)
        else:
            raise TimeoutError("Real integration did not finish")
        # Prove simultaneous byte growth, not just simultaneous status labels.
        identities = {"bt": set(bt_ids[1:]), "file": {t["id"] for t in queue.tasks if "file_transfer" in t["raw_options"]},
                      "video": {t["id"] for t in queue.tasks if "bt" not in t["raw_options"] and "file_transfer" not in t["raw_options"]}}
        overlap = []
        simultaneous_files = []
        simultaneous_bt = []
        for before, after in zip(samples, samples[1:]):
            growth = {kind: sum(after["bytes"][i]-before["bytes"][i] for i in ids) for kind, ids in identities.items() if kind != "bt"}
            growth["bt"] = sum(after["bt_native"][i]["payload"]-before["bt_native"][i]["payload"] for i in identities["bt"]
                if i in before["bt_native"] and i in after["bt_native"] and
                before["bt_native"][i]["attempt"] == after["bt_native"][i]["attempt"])
            if all(value > 0 for value in growth.values()): overlap.append({"start": before["at"], "end": after["at"], "growth": growth})
            if all(after["bytes"][i] > before["bytes"][i] for i in identities["file"]):
                simultaneous_files.append(after["at"])
            advancing_bt = [i for i in identities["bt"] if i in before["bt_native"] and i in after["bt_native"]
                and before["bt_native"][i]["attempt"] == after["bt_native"][i]["attempt"]
                and after["bt_native"][i]["payload"] > before["bt_native"][i]["payload"]]
            if len(advancing_bt) >= 2:
                simultaneous_bt.append(after["at"])
        assert len(overlap) >= 3, "No measured three-engine overlap"
        assert len(simultaneous_files) >= 3 and len(simultaneous_bt) >= 3, "No measured within-category overlap"
        checks.append({"actual_three_engine_overlap": overlap})
        checks.append({"two_http_payload_windows": simultaneous_files, "multiple_bt_payload_windows": simultaneous_bt})
        for identity, record in zip(bt_ids[1:], demo["seasons"]):
            task = queue.get_task(identity)
            for relative, expected in record["sha256"].items():
                assert digest(Path(task["raw_options"]["bt"]["root"])/relative) == expected
            assert task["raw_options"]["bt"]["selected_complete"]
        for task in queue.tasks:
            if task["id"] in identities["file"]: assert digest(task["final_filepath"]) == demo["ordinary_sha256"]
            if task["id"] in identities["video"]: assert digest(task["final_filepath"]) == demo["media_sha256"]
        for record in [demo["peerless"], *demo["seasons"]]: assert digest(record["path"]) == record["metainfo_sha256"]
        assert "libtorrent" not in sys.modules
        backend.prepareExit()
        dispose_qml_engine(scenes.pop())
        restarted = opened()
        assert restarted._queue.policy["bt"] == 3 and restarted._queue.policy["mode"] == "independent"
        task = restarted._queue.get_task(bt_ids[0])
        assert task["status"] == "paused" and not restarted.btController.owner.process
        assert len(restarted._queue.get_task(chosen)["raw_options"]["bt"]["trackers"]["effective"]) == 1
        assert not warnings, warnings
        checks.append({"all_content_hashes": "PASS", "restart_paused_and_tracker_persistence": "PASS", "gui_native_import": False})
        result["status"] = "CHECKS_PASS_PENDING_CLEANUP"
    except BaseException as error:
        result.update(status="FAIL", error_type=type(error).__name__, error=str(error))
        raise
    finally:
        cleanup = []
        for backend in backends:
            try: backend.prepareExit()
            except Exception as error: cleanup.append(type(error).__name__)
        if app:
            from mediadock.app import dispose_qml_engine
            for scene in scenes:
                try: dispose_qml_engine(scene)
                except Exception as error: cleanup.append(type(error).__name__)
        try: fixture.close()
        except Exception as error: cleanup.append(type(error).__name__)
        result["cleanup_errors"] = cleanup
        result["hosts"] = [b.btController.owner.diagnostics() for b in backends]
        result["fixture_exit"] = fixture.process.returncode
        engines = []
        for backend in backends:
            owner = backend._file_engine.owner
            process = owner.process
            try:
                if process is not None: process.wait(timeout=8)
                engines.append({"aria2_started": process is not None, "aria2_exit": process.returncode if process else None,
                    "aria2_stop_reason": owner._stop_reason, "video_active": backend._coordinator.has_active_processes})
            except Exception as error: cleanup.append(type(error).__name__)
        result["other_engines"] = engines
        video_exits = []
        for pid, (kernel, handle, creation) in video_handles.items():
            try:
                video_exits.append({"pid": pid, "creation": creation, "exited": kernel.WaitForSingleObject(handle, 5000) == 0})
            finally:
                kernel.CloseHandle(handle)
        result["video_process_exits"] = video_exits
        hosts_ok = all((h["exit_code"] == 0 and h["exit_reason"] == "normal_close") if b.btController.owner.process is not None
                       else h["exit_reason"] == "not_started" for b, h in zip(backends, result["hosts"]))
        others_ok = all(not item["video_active"] and (not item["aria2_started"] or
            item["aria2_exit"] == 0 and item["aria2_stop_reason"] == "normal_shutdown") for item in engines)
        clean = not cleanup and hosts_ok and others_ok and all(item["exited"] for item in video_exits) and fixture.process.returncode == 0
        if result["status"] == "CHECKS_PASS_PENDING_CLEANUP" and not video_exits:
            clean = False
        result["status"] = "PASS" if result["status"] == "CHECKS_PASS_PENDING_CLEANUP" and clean else "FAIL"
        save()
        assert clean, "Process/QML cleanup did not converge; see retained evidence"
    print(json.dumps({"status": result["status"], "evidence": str(work / "result.json")}), flush=True)


if __name__ == "__main__":
    main()
