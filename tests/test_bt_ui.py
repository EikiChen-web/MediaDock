from copy import deepcopy

import pytest
from PySide6.QtCore import QObject, QUrl
from PySide6.QtQml import QQmlApplicationEngine

from mediadock.app import dispose_qml_engine
from mediadock.models.enums import Theme
from mediadock.ui.bt_file_model import BtFileModel
from mediadock.core.bt_transfer import make_bt_task
from test_aria2_ui import backend, qapp, ROOT
from test_bt_core import metadata


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
def test_bt_dialog_tree_and_details_render(backend, qapp, theme, tmp_path):
    backend._settings_model.general.theme = theme
    controller = backend.btController
    controller.preview = metadata()
    controller.files.reset(controller.preview["files"])
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda values: warnings.extend(str(v.toString()) for v in values))
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    try:
        assert engine.rootObjects()
        root = engine.rootObjects()[0]
        backend.setWorkspace("bt")
        dialog = root.findChild(QObject, "btInputArea")
        qapp.processEvents()
        assert dialog.property("visible")
        assert root.findChild(QObject, "btWorkspaceEntry")
        assert controller.fileModel.rowCount() == 3
        controller.files.selectAll(False)
        assert "0 个文件" in controller.selectedSummary
        controller.files.selectRow(0, True)
        assert "2 个文件" in controller.selectedSummary
        assert not backend._bt_engine.owner.process
        backend.setWorkspace("video")
        qapp.processEvents()
        task = backend._queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], "loopback"))
        backend.openTaskDetails(task["id"])
        details = next(o for o in root.findChildren(QObject) if o.property("title") == "BT 任务详情")
        qapp.processEvents()
        assert details.property("visible")
        assert backend.btDetails["hashes"] == metadata()["hashes"]
        backend.copyBtDiagnostics()
        copied = qapp.clipboard().text()
        assert str(tmp_path) not in copied
        import json
        diagnostic = json.loads(copied)
        assert diagnostic["global_rates"]["bt"]["scope"] == "session_including_local_peers"
        assert "manual_peers" not in copied and "peer_address" not in copied
        details.close()
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


@pytest.mark.parametrize("changed", ["source", "network"])
def test_ready_preview_is_invalidated_when_displayed_input_changes(backend, qapp, tmp_path, changed):
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda values: warnings.extend(v.toString() for v in values))
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(ROOT / "src/mediadock/qml/Main.qml")))
    try:
        root = engine.rootObjects()[0]
        source = root.findChild(QObject, "btSource")
        network = root.findChild(QObject, "btNetwork")
        source.setProperty("text", "A.torrent")
        controller = backend.btController
        controller.network = "direct"
        controller.preview = metadata()
        controller.files.reset(controller.preview["files"])
        controller.stateChanged.emit()
        qapp.processEvents()
        assert controller.ready
        assert root.findChild(QObject, "btStart").property("enabled")
        if changed == "source":
            source.setProperty("text", "B.torrent")
        else:
            # A draft editor no longer changes global state. Only Settings Apply
            # triggers the existing preview cancellation/profile switch contract.
            assert controller.applyNetwork("loopback", "", 0, 0, False, False, False, False)
        qapp.processEvents()
        assert not controller.ready
        assert not root.findChild(QObject, "btStart").property("enabled")
        assert not controller.enqueue(str(tmp_path), True, 0, 0)
        assert not backend._queue.tasks
        assert not controller.owner.process
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


def test_bt_cancel_rejects_already_queued_preview_result(backend):
    controller = backend.btController
    controller.preview_generation = 3
    controller.preview_active = True
    controller.cancelPreview()
    controller._apply(3, "preview", {"value": metadata(), "error": "", "cancelled": False})
    assert not controller.preview_active
    assert controller.preview is None


def test_progress_keeps_peer_endpoints_for_restart(backend, tmp_path):
    from mediadock.services.bt_engine import BtAttempt
    meta = metadata()
    meta["peers"] = [["127.0.0.1", 12345]]
    task = backend._queue.enqueue(make_bt_task(meta, str(tmp_path), [4, 0], "loopback"))
    attempt = BtAttempt(task["id"], 1, task["raw_options"]["bt"])
    backend._bt_engine.attempts[task["id"]] = attempt
    backend._bt_engine._apply(attempt, "progress", {"phase": "downloading", "upload_rate": 0,
        "uploaded": 25, "peers": 3, "connected_seeds": 1, "full_seed": False, "file_progress": [10, 0],
        "resume_state": "missing", "tracker_error": 0, "downloaded": 10, "total": 100, "download_rate": 5})
    bt = backend._queue.get_task(task["id"])["raw_options"]["bt"]
    assert bt["peers"] == meta["peers"]
    assert bt["connected_peers"] == 3


def test_flush_error_after_complete_status_prevents_delivery(backend, monkeypatch):
    from types import SimpleNamespace
    from mediadock.services.bt_engine import BtAttempt
    events = []
    owner = SimpleNamespace(request=lambda op, *a, **kwargs:
        {**kwargs['data'], 'applied': True} if op == 'limits' else {"error": "", "complete": True},
        add_converged=lambda *a: {}, stop_converged=lambda *a: {"resume_saved": True, "error": "BT 磁盘错误"})
    with monkeypatch.context() as patch:
        patch.setattr(backend._bt_engine, "owner", owner)
        patch.setattr(backend._bt_engine, "emit_event", lambda token, kind, value: events.append((kind, value)))
        backend._bt_engine._run(BtAttempt("abc", 1, {"network": "loopback", "share": False}))
    kind, value = events[-1]
    assert kind == "stopped" and not value["finished"]
    assert value["error"] == "BT 磁盘错误"


def test_large_file_selection_uses_model_no_disk_access(qapp):
    model = BtFileModel()
    files = [{"index": i, "path": f"folder/f{i:05d}.bin", "size": i + 1, "pad": False} for i in range(10000)]
    model.reset(files)
    assert model.rowCount() == 10001
    model.selectAll(False)
    model.selectRow(0, True)
    assert all(model.choices)
    model.update_progress([0] * len(files))
    assert model.data(model.index(1), model.roles.keys().__iter__().__next__()) is not None


def test_real_update_worker_blocks_bt_preview_and_queue(backend, qapp, tmp_path):
    from threading import Event
    from test_github_tool_updates import _bundle, _wait, FakeProvider, _release
    entered, release = Event(), Event()
    class Slow(FakeProvider):
        def download_asset(self, *args):
            entered.set()
            assert release.wait(5)
            return super().download_asset(*args)
    provider = Slow({"yt-dlp": _release("yt-dlp", "2026.08.19", {"yt-dlp": b"new"})}, {"yt-dlp.exe": b"new"})
    service = _bundle(tmp_path / "updater", provider)
    backend._tool_updates.close()
    backend._tool_updates = service
    service.stateChanged.connect(backend._sync_tool_update_scheduling)
    service.checkTool("yt-dlp")
    service._background = True
    try:
        service.updateTool("yt-dlp")
        _wait(qapp, entered.is_set)
        assert service.updating and backend._queue.scheduling_blocked
        backend.btController.readSource("magnet:?xt=urn:btih:" + "a" * 40, "loopback")
        assert not backend.btController.busy
        assert backend._bt_engine.owner.process is None
        backend._queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], "loopback"), start=True)
        assert not backend._queue.running_ids
    finally:
        # Leave queued test task stopped when the real worker releases its gate.
        try:
            for task in backend._queue.tasks:
                backend._queue.pause(task["id"])
        finally:
            release.set()
        _wait(qapp, lambda: not service.busy)
        service.close()
        service._executor.shutdown(wait=True)
