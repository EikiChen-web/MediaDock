"""Real source GUI/Queue transfer, pause and restart against bt_demo's local seed."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True)
    parser.add_argument("--host", required=True)
    args = parser.parse_args()
    if not args.id.isalnum():
        raise ValueError("Invalid run ID")
    work = ROOT / ".cache/bt2a" / args.id
    work.mkdir()
    demo = json.loads((ROOT / ".cache/bt2a/demo/status.json").read_text())
    assert demo["state"] == "running" and time.time() - demo["heartbeat"] < 5
    os.environ.update(MEDIADOCK_PROJECT_ROOT=str(ROOT), MEDIADOCK_DATA_DIR=str(work / "data"),
        MEDIADOCK_BT_HOST=str(Path(args.host).resolve()), QT_QPA_PLATFORM="offscreen", QT_QUICK_CONTROLS_STYLE="Basic",
        TEMP=str(work), TMP=str(work))
    os.environ.pop("MEDIADOCK_BT_PYTHON", None)
    from PySide6.QtCore import QTimer, QUrl
    from PySide6.QtWidgets import QApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from mediadock.ui.backend import AppBackend
    from mediadock.app import dispose_qml_engine
    app = QApplication.instance() or QApplication([])
    backends, scenes, warnings, checks = [], [], [], []
    ticks = []
    timer = QTimer()
    timer.setInterval(10)
    timer.timeout.connect(lambda: ticks.append(time.monotonic()))
    timer.start()
    def until(predicate, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            app.processEvents()
            if predicate():
                return
            time.sleep(.005)
        raise TimeoutError("GUI gate deadline")
    def open_backend():
        backend = AppBackend()
        backends.append(backend)
        backend._tool_updates.savePreferences(False, False, "daily", "stable")
        scene = QQmlApplicationEngine()
        scenes.append(scene)
        scene.warnings.connect(lambda values: warnings.extend(v.toString() for v in values))
        scene.setInitialProperties({"backend": backend})
        scene.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
        for name in ("_startup_diagnostics_timer", "_startup_update_timer", "_proxy_timer"):
            getattr(backend, name).stop()
        assert scene.rootObjects()
        return backend
    try:
        backend = open_backend()
        controller = backend.btController
        controller.readSource(demo["torrent"], "loopback")
        until(lambda: not controller.busy)
        assert controller.ready, controller.message
        controller.files.selectAll(False)
        selected = next(i for i, row in enumerate(controller.files.rows) if row["path"] == "Demo/small.bin")
        controller.files.selectRow(selected, True)
        assert controller.enqueue(str(work), True, 14000, 32000)
        until(lambda: bool(backend._queue.tasks))
        task_id = backend._queue.tasks[0]["id"]
        def state():
            return backend._queue.get_task(task_id)
        until(lambda: state()["downloaded_bytes"] > 65536, 25)
        backend._queue.pause(task_id)
        until(lambda: not backend._engine_router.is_running(task_id))
        assert state()["status"] == "paused"
        assert state()["raw_options"]["bt"]["resume_generation"] > 0
        checks.append({"pause_confirmed": True})
        backend.prepareExit()
        assert backend._bt_engine.owner.diagnostics()["exit_code"] == 0
        dispose_qml_engine(scenes.pop())
        backend = open_backend()
        assert state()["status"] == "paused"
        assert not backend._bt_engine.owner.process
        backend._queue.resume(task_id)
        progress = []
        deadline = time.monotonic() + 110
        last = state()["downloaded_bytes"]
        while state()["status"] not in {"completed", "failed"}:
            app.processEvents()
            value = state()["downloaded_bytes"]
            if value > last:
                progress.append((time.monotonic(), value))
                last = value
            if time.monotonic() > deadline:
                raise TimeoutError("GUI transfer deadline")
            time.sleep(.01)
        assert state()["status"] == "completed", state()["error_message"]
        bt = state()["raw_options"]["bt"]
        path = Path(bt["root"]) / "Demo/small.bin"
        assert hashlib.sha256(path.read_bytes()).hexdigest() == demo["sha256"]["Demo/small.bin"]
        assert bt["selected_complete"] and not bt["full_seed"]
        assert not backend._engine_router.has_active_processes
        duration = progress[-1][0] - progress[0][0]
        assert duration >= 60
        # Restrict heartbeat measurement to actual resumed transfer, not deliberate app shutdown.
        active_ticks = [t for t in ticks if progress[0][0] <= t <= progress[-1][0]]
        max_gap = max(b - a for a, b in zip(active_ticks, active_ticks[1:]))
        assert max_gap < 1.0
        backend.openTaskDetails(task_id)
        app.processEvents()
        assert backend.btDetails["task_id"] == task_id
        checks.append({"restart_paused": True, "selected_complete": True,
            "growth_seconds": duration, "gui_max_tick_gap": max_gap, "sha256": demo["sha256"]["Demo/small.bin"]})
        assert not warnings, warnings
    finally:
        timer.stop()
        cleanup_errors = []
        for backend in backends:
            try:
                backend.prepareExit()
            except Exception as error:
                cleanup_errors.append(type(error).__name__)
        for scene in scenes:
            try:
                dispose_qml_engine(scene)
            except Exception as error:
                cleanup_errors.append(type(error).__name__)
        evidence = {"checks": checks, "qml_warnings": warnings, "cleanup_errors": cleanup_errors,
                    "hosts": [b._bt_engine.owner.diagnostics() for b in backends]}
        (work / "evidence.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    assert all(h["exit_code"] == 0 and h["exit_reason"] == "normal_close" for h in evidence["hosts"])
    assert not cleanup_errors
    (work / "result.json").write_text(json.dumps({"status": "PASS", **evidence}, indent=2), encoding="utf-8")
    print(json.dumps({"status": "PASS", "checks": checks}), flush=True)


if __name__ == "__main__":
    main()
