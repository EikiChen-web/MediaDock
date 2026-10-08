"""RC7 source GUI + packaged Host gate with actual global rates and 3→4→3."""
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
    fixture = Child([str(native), "-B", str(ROOT / "scripts/btux_fixture.py"), "--root", str(work / "fixture"), "--healthy", "4"], ROOT, env)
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
        from PySide6.QtCore import QObject, QPointF, QUrl, Qt, QEventLoop
        from PySide6.QtQml import QQmlApplicationEngine
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from mediadock.ui.backend import AppBackend
        from mediadock.app import dispose_qml_engine
        app = QApplication.instance() or QApplication([])
        def pump():
            app.processEvents(QEventLoop.AllEvents, 5)
        def until(predicate, timeout=35):
            deadline = time.monotonic()+timeout
            while time.monotonic() < deadline:
                pump()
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
        # Preserve a long enough real transfer window for the existing
        # rotation/concurrency controls; per-task caps are now history only.
        assert backend.saveSettings({"btDownloadLimit": 65536, "btUploadLimit": 32768,
                                     "fileDownloadLimit": 131072, "videoDownloadLimit": 65536})
        policy = {**backend.concurrencySettings, "mode": "independent", "bt": 3, "file": 2, "video": 1,
                  "rotation": True, "rotation_seconds": 120}
        assert backend.saveConcurrency(policy, True)
        controller = backend.btController
        waiting_samples = {}
        def native_progress(token, kind, value):
            if kind == "progress" and controller.attempts.get(token.task) is token and not token.stop.is_set():
                if value.get("phase") == "waiting_peers" and value.get("peers") == 0 and value["payload"] == 0 and value["payload_upload"] == 0:
                    key = (token.task, token.attempt, controller.networkProfile["generation"])
                    waiting_samples.setdefault(key, time.monotonic())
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
        assert item["state"] == "error" and len(queue.tasks) == 5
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
        assert len(queue.tasks) == 8
        identities = {"bt": set(bt_ids[1:]), "file": {t["id"] for t in queue.queue_for("http").tasks},
                      "video": {t["id"] for t in queue.queue_for("video").tasks}}
        models = {"bt": backend.btTaskModel, "http": backend.httpTaskModel, "video": backend.videoTaskModel}
        assert {kind: model.rowCount() for kind, model in models.items()} == {"bt": 5, "http": 2, "video": 1}
        assert all({task["queue_kind"] for task in queue.queue_for(kind).tasks} == {kind} for kind in models)
        queue.pump()
        from bt_demo import process_handle
        began = time.monotonic()
        yielded = False
        paused_health = False
        resumed_tracker_confirmed = False
        original_attempt = None
        profile_isolated = False
        raised_cap = False
        lowered_cap = False
        last_sample = 0
        deadline = began+500
        while time.monotonic() < deadline:
            pump()
            now = time.monotonic()
            tasks = queue.tasks
            for downloader in backend._coordinator._downloads.values():
                pid = downloader._process.process_id
                if pid and pid not in video_handles:
                    video_handles[pid] = process_handle(pid)
            failed = [task for task in tasks if task["status"] == "failed"]
            assert not failed, [(t["id"], t["error_code"], t["error_message"]) for t in failed]
            usage = queue.category_usage()
            assert usage["bt"] <= (4 if raised_cap else 3) and usage["file"] <= 2 and usage["video"] <= 1
            if now-last_sample >= .5:
                samples.append({"at": now, "usage": usage, "bytes": {t["id"]: t["downloaded_bytes"] for t in tasks},
                    "bt_native": deepcopy(native_samples),
                    "phase": {t["id"]: t["raw_options"].get("bt", {}).get("phase") for t in tasks}})
                last_sample = now
                save()
            if not profile_isolated and all(queue.get_task(identity)["downloaded_bytes"] > 1024**2
                    for identity in identities["file"] | identities["video"]) and queue.get_task(chosen)["downloaded_bytes"] > 1024**2:
                continuous = {identity: queue.get_task(identity) for identity in identities["file"] | identities["video"]}
                starts = {identity: queue.get_task(identity)["raw_options"]["file_transfer"]["attempt"] for identity in identities["file"]}
                video_pids = {identity: backend._coordinator._downloads[identity]._process.process_id for identity in identities["video"]}
                window = scenes[-1].rootObjects()[0]
                for kind in ("http", "bt", "video", "bt"):
                    button = window.findChild(QObject, kind + "WorkspaceEntry")
                    assert button is not None and button.isVisible() and button.isEnabled()
                    point = button.mapToScene(QPointF(button.width()/2, button.height()/2)).toPoint()
                    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
                    pump()
                    assert backend.workspace == kind
                    assert all(identity in queue.running_ids for identity in continuous)
                old_owner = controller.owner
                old_generation = controller.networkProfile["generation"]
                assert controller.applyNetwork("loopback", "", 0, 0, False, False, False, False)
                until(lambda: not controller.switching, timeout=40)
                assert controller.networkProfile["generation"] != old_generation
                until(lambda: all(queue.get_task(identity)["downloaded_bytes"] > snapshot["downloaded_bytes"]
                                  for identity, snapshot in continuous.items()), timeout=25)
                assert all(queue.get_task(identity)["status"] == "downloading" for identity in continuous)
                assert all(queue.get_task(identity)["raw_options"]["file_transfer"]["attempt"] == starts[identity] for identity in starts)
                assert all(backend._coordinator._downloads[identity]._process.process_id == video_pids[identity] for identity in video_pids)
                assert not any(event["event"] in {"paused", "cancelled", "failed"} and event["id"] in continuous for event in events)
                diagnostics = old_owner.diagnostics()
                assert diagnostics["exit_code"] == 0 and diagnostics["exit_reason"] == "normal_close"
                for identity in bt_ids:
                    assert queue.get_task(identity)["status"] == "paused"
                    assert controller.adoptCurrentProfile(identity)
                    queue.resume(identity, start=False)
                queue.pump(kind="bt")
                profile_isolated = True
                rotation_generation = controller.networkProfile["generation"]
                checks.append({"workspace_models_and_navigation": "PASS", "BT_profile_isolation": "PASS",
                               "HTTP_attempts_unchanged": starts, "old_BT_host": diagnostics,
                               "video_process_ids_unchanged": video_pids,
                               "continuous_growth": {identity: queue.get_task(identity)["downloaded_bytes"] - snapshot["downloaded_bytes"]
                                                      for identity, snapshot in continuous.items()}})
            if not paused_health and queue.get_task(chosen)["downloaded_bytes"] > 1024**2:
                config = queue.get_task(chosen)["raw_options"]["bt"]["trackers"]
                if config["applied_revision"] != config["revision"] or not controller.tracker_snapshot(chosen)["can_announce"]:
                    time.sleep(.005)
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
                attempt = task["raw_options"]["bt"]["attempt"]
                first_wait = waiting_samples[(bt_ids[0], attempt, rotation_generation)]
                yielded_at = next(e["at"] for e in events if e["event"] == "yielded" and e["id"] == bt_ids[0])
                # Signal delivery follows the scheduler's observation by a few milliseconds.
                assert yielded_at - first_wait >= 120 - .05
                assert task["status"] == "pending" and task["downloaded_bytes"] == 0
                assert bt_ids[0] not in queue.running_ids
                queue.pause(bt_ids[0])
                checks.append({"rotation_confirmed": True, "elapsed": yielded_at-first_wait,
                    "first_new_generation_wait": first_wait, "yielded_at": yielded_at, "profile_generation": rotation_generation,
                    "checkpoint": task["raw_options"]["bt"].get("resume_generation"), "user_pause_overrides": True})
            if yielded and not raised_cap and queue.category_usage()["bt"] == 3:
                assert profile_isolated
                assert backend.saveConcurrency({**backend.concurrencySettings, "bt": 4}, False)
                raised_cap = True
            fourth = queue.get_task(bt_ids[4])
            four_growth = (len(samples) >= 2 and all(identity in samples[-2]["bt_native"] and identity in samples[-1]["bt_native"]
                           and samples[-2]["bt_native"][identity]["attempt"] == samples[-1]["bt_native"][identity]["attempt"]
                           and samples[-1]["bt_native"][identity]["payload"] > samples[-2]["bt_native"][identity]["payload"]
                           for identity in bt_ids[1:]))
            if raised_cap and not lowered_cap and fourth["downloaded_bytes"] > 32768 and four_growth:
                healthy_active = set(bt_ids[1:])
                assert queue.queue_for("bt").running_ids == healthy_active
                attempts = {identity: queue.get_task(identity)["raw_options"]["bt"]["attempt"] for identity in healthy_active}
                assert backend.saveConcurrency({**backend.concurrencySettings, "bt": 3}, False)
                assert queue.queue_for("bt").running_ids == healthy_active
                assert all(queue.get_task(identity)["raw_options"]["bt"]["attempt"] == attempts[identity] for identity in attempts)
                peerless_attempt = queue.get_task(bt_ids[0])["raw_options"]["bt"]["attempt"]
                queue.resume(bt_ids[0], start=False); queue.pump(kind="bt")
                assert queue.get_task(bt_ids[0])["status"] == "pending" and bt_ids[0] not in queue.running_ids
                assert queue.get_task(bt_ids[0])["raw_options"]["bt"]["attempt"] == peerless_attempt
                queue.pause(bt_ids[0], schedule=False)
                lowered_cap = True
                checks.append({"BT_3_to_4_four_healthy_payloads": "PASS", "BT_4_to_3_no_forced_stop": "PASS",
                               "new_admission_blocked": "PASS", "active_attempts": attempts})
                # The 64 KiB/s session budget preserves the 120-second
                # rotation and four-way growth windows, even if one peer
                # temporarily consumes the entire budget. Increase it only
                # after those assertions, to finish owned content promptly.
                assert backend.saveSettings({"btDownloadLimit": 524288})
                until(lambda: controller.rateStatus["state"] == "applied")
                assert controller.rateStatus["download"] == 524288
                checks.append({"staged_BT_global_download_bps": [65536, 524288],
                               "increase_after_four_way_growth": True, "engine_ack": controller.rateStatus})
            healthy = [t for t in tasks if t["id"] != bt_ids[0]]
            if yielded and profile_isolated and lowered_cap and resumed_tracker_confirmed and all(t["status"] == "completed" for t in healthy):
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
        assert backend.prepareExit()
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
            app.processEvents(QEventLoop.AllEvents, 5)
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
        clean = not warnings and not cleanup and hosts_ok and others_ok and all(item["exited"] for item in video_exits) and fixture.process.returncode == 0
        if result["status"] == "CHECKS_PASS_PENDING_CLEANUP" and not video_exits:
            clean = False
        result["status"] = "PASS" if result["status"] == "CHECKS_PASS_PENDING_CLEANUP" and clean else "FAIL"
        save()
        assert clean, "Process/QML cleanup did not converge; see retained evidence"
    print(json.dumps({"status": result["status"], "evidence": str(work / "result.json")}), flush=True)


if __name__ == "__main__":
    main()
