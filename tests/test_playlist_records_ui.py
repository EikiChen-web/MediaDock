from __future__ import annotations

import os
from pathlib import Path
import threading
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import pytest
from PySide6.QtCore import QObject, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from mediadock.app import dispose_qml_engine
from mediadock.core.playlist import normalize_playlist_payload
from mediadock.core.command_builder import CommandBuilder
from mediadock.core.tool_resolver import ToolResolver
from mediadock.core.tool_update_provider import ToolUpdateRelease
from mediadock.models.enums import Theme
from mediadock.models.task import DownloadTask
from mediadock.ui.backend import AppBackend
from mediadock.ui.playlist_model import PlaylistEntryModel


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def payload():
    return normalize_playlist_payload({"_type": "playlist", "id": "PLTEST", "entries": [
        {"id": "AAAAAAAAAAA", "title": "match first"},
        {"id": "AAAAAAAAAAA", "title": "match duplicate"},
        {"id": "BBBBBBBBBBB", "title": "outside"},
        {"id": "CCCCCCCCCCC", "title": "match recorded"},
        {"id": "DDDDDDDDDDD", "title": "match queued"},
        {"id": "EEEEEEEEEEE", "title": "match unknown"},
    ]}).to_dict()


def records():
    return {
        "youtube:AAAAAAAAAAA": {"known": True, "recorded": False, "queue": "none", "label": "未发现下载记录"},
        "youtube:BBBBBBBBBBB": {"known": True, "recorded": False, "queue": "none", "label": "未发现下载记录"},
        "youtube:CCCCCCCCCCC": {"known": True, "recorded": True, "file": "missing", "queue": "none", "label": "已有下载记录 · 文件缺失"},
        "youtube:DDDDDDDDDDD": {"known": True, "recorded": False, "queue": "queued", "label": "已在队列"},
        "youtube:EEEEEEEEEEE": {"known": False, "recorded": False, "queue": "none", "label": "记录读取失败"},
    }


def visual_child(item, name):
    if item.objectName() == name:
        return item
    for child in item.childItems():
        found = visual_child(child, name)
        if found is not None:
            return found
    return None


def test_select_undownloaded_replaces_only_scope_and_deduplicates(qapp):
    model = PlaylistEntryModel()
    model.set_result(payload())
    model.update_records(records())
    model.selectAll()
    model.setSearchText("match")
    model.selectUndownloaded()
    assert [e["row_key"] for e in model.selected_entries()] == ["0", "2"]
    assert model.hiddenSelectedCount == 1
    assert model.selectedCount == 2
    assert model.visibleCount == 5
    assert model.recordedCount == 1
    assert model.unknownCount == 1
    model.setSearchText("")
    model.setSelected("1", True)  # Manual duplicate selection remains supported.
    assert model.selectedCount == 3
    model.selectUndownloaded()
    assert model.selectedCount == 2


def test_refresh_and_filter_keep_occurrence_selection(qapp):
    model = PlaylistEntryModel()
    model.set_result(payload())
    model.setSelected("1", True)
    model.setSearchText("outside")
    model.update_records(records())
    assert model.hiddenSelectedCount == 1
    model.mark_records_pending()
    assert model.selectedCount == 1
    model.selectUndownloaded()
    assert [e["row_key"] for e in model.selected_entries()] == ["1"]
    model.setSearchText("match")
    assert model.data(model.index(1), model.SelectedRole) is True


@pytest.fixture
def backend(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIADOCK_DATA_DIR", str(tmp_path / "state"))
    resolver = ToolResolver(application_dir=tmp_path / "bundle", user_data_dir=tmp_path / "state",
                            project_root=tmp_path / "empty", path_resolver=lambda _: None)
    obj = AppBackend(tool_resolver=resolver)
    monkeypatch.setattr(obj._diagnostics, "run", lambda _: None)
    monkeypatch.setattr(obj._thumbnail_cache, "fetch", lambda _: None)
    obj._settings_model.network.youtube_require_proxy = False
    yield obj
    obj.prepareExit()


def test_enqueue_rechecks_queue_and_reports_counts(backend, tmp_path):
    backend._playlist_result = payload()
    backend._playlist_model.set_result(payload())
    backend._playlist_model.setSelected("0", True)
    backend._playlist_model.setSelected("2", True)
    existing = backend._queue.enqueue(DownloadTask(url="https://www.youtube.com/watch?v=AAAAAAAAAAA", site="youtube"))
    notices = []
    backend.toastRequested.connect(lambda message, kind: notices.append(message))
    backend.enqueuePlaylistSelection(False, "最高 1080p", "MP4", str(tmp_path), False, "auto", "")
    tasks = backend._queue.tasks
    assert len(tasks) == 2
    added = next(t for t in tasks if t["id"] != existing["id"])
    assert added["url"] == "https://www.youtube.com/watch?v=BBBBBBBBBBB"
    assert added["kind"] == "single"
    assert added["quality"] == "1080p" and added["container"] == "mp4"
    assert added["playlist_index"] == 3 and added["playlist_id"] == "PLTEST"
    assert "排除 1" in notices[-1]


@pytest.mark.parametrize("include_other", [False, True])
def test_duplicate_playlist_batch_starts_only_one_command_per_video(backend, tmp_path, monkeypatch, include_other):
    commands = []

    def start(task):
        commands.append(CommandBuilder(backend._settings_model).build_process_command(DownloadTask.from_dict(task)))
        return True

    monkeypatch.setattr(backend._coordinator, "start_task", start)
    from mediadock.core.queue_policy import legacy_policy
    backend._queue.configure_policy({**legacy_policy(), "video": 2})
    notices = []
    backend.toastRequested.connect(lambda message, kind: notices.append(message))
    backend._playlist_result = payload()
    backend._playlist_model.set_result(payload())
    backend._playlist_model.setSelected("0", True)
    backend._playlist_model.setSelected("1", True)
    assert backend._playlist_model.selectedCount == 2
    if include_other:
        backend._playlist_model.setSelected("2", True)
    backend.enqueuePlaylistSelection(True, "", "", str(tmp_path), False, "auto", "")
    assert len(backend._queue.tasks) == 1 + int(include_other)
    assert len(commands) == len(backend._queue.running_ids) == 1 + int(include_other)
    assert sum("https://www.youtube.com/watch?v=AAAAAAAAAAA" in command.arguments for command in commands) == 1
    assert "排除 1 个批次内重复视频条目" in notices[-1]


def test_duplicate_playlist_batch_invalid_first_does_not_claim_identity(backend, tmp_path, monkeypatch):
    data = payload()
    data["entries"][0]["playlist_index"] = 0
    backend._playlist_result = data
    monkeypatch.setattr(backend._playlist_model, "selected_entries", lambda: data["entries"][:2])
    backend.enqueuePlaylistSelection(False, "", "", str(tmp_path), False, "auto", "")
    assert len(backend._queue.tasks) == 1
    assert backend._queue.tasks[0]["playlist_index"] == 2


@pytest.mark.parametrize("availability,allowed", [
    ("", True), ("public", True), ("unlisted", True), ("private", False),
    ("premium_only", False), ("subscriber_only", False), ("needs_auth", False),
    ("unknown_new_state", False),
])
def test_playlist_availability_semantics_and_enqueue_revalidation(backend, tmp_path, monkeypatch, availability, allowed):
    result = normalize_playlist_payload({"_type": "playlist", "id": "PLTEST", "entries": [
        {"id": "AAAAAAAAAAA", "availability": availability},
    ]})
    assert result.entries[0].selectable is allowed
    data = result.to_dict()
    assert data["entries"][0]["is_available"] is allowed
    backend._playlist_result = data
    backend._playlist_model.set_result(data)
    backend._playlist_model.selectAll()
    assert backend._playlist_model.selectedCount == int(allowed)
    # Bypass UI filtering to prove submission independently enforces the same rule.
    monkeypatch.setattr(backend._playlist_model, "selected_entries", lambda: data["entries"])
    backend.enqueuePlaylistSelection(False, "", "", str(tmp_path), False, "auto", "")
    assert len(backend._queue.tasks) == int(allowed)
    if allowed:
        assert backend._queue.tasks[0]["kind"] == "single"


@pytest.mark.parametrize("operation", ["update", "update_all"])
@pytest.mark.parametrize("fails", [False, True])
def test_updater_queue_scheduling_gate_covers_background_operation(backend, monkeypatch, operation, fails):
    service = backend._tool_updates
    queue = backend._queue
    started = []
    monkeypatch.setattr(backend._coordinator, "start_task", lambda task: started.append(task["id"]) or True)
    task = queue.enqueue(DownloadTask(url="https://www.youtube.com/watch?v=AAAAAAAAAAA", site="youtube",
                                     proxy_mode="proxy"))
    completed = queue.enqueue(DownloadTask(url="https://www.youtube.com/watch?v=BBBBBBBBBBB", site="youtube"))
    queue.complete(completed["id"], schedule=False)
    queue.set_proxy_available(False)
    assert queue.get_task(task["id"])["status"] == "waiting_network"
    service._records["yt-dlp"].can_update = True
    service._releases["yt-dlp"] = ToolUpdateRelease("yt-dlp", "2.0.0", ())
    entered, release = threading.Event(), threading.Event()
    observed = []

    def transaction(record, update):
        observed.append(queue.scheduling_blocked)
        entered.set()
        assert release.wait(5), "test did not release simulated transaction"
        if fails:
            raise OSError("simulated update failure")

    monkeypatch.setattr(service, "_transactional_update", transaction)
    pump = Mock(wraps=queue.pump)
    monkeypatch.setattr(queue, "pump", pump)
    outcomes = []
    service.operationFinished.connect(lambda op, ok: outcomes.append((op, ok)))
    try:
        if operation == "update_all":
            service.updateAll()
        else:
            service.updateTool("yt-dlp")
        assert service.updating and queue.scheduling_blocked
        assert entered.wait(2)
        assert observed == [True]  # Gate is already set when the worker enters.
        assert queue.set_proxy_available(True) == []
        backend.removeTask(completed["id"])
        queue.configure_policy({**queue.policy, "video": 2})
        queue.queue_for("video").process_stopped(completed["id"])
        assert queue.get_task(task["id"])["status"] == "pending"
        assert started == []
        pump.reset_mock()
    finally:
        release.set()
        for _ in range(100):
            if not service.busy:
                break
            QTest.qWait(10)
    assert not service.busy and not queue.scheduling_blocked
    assert outcomes == [(operation, not fails)]
    assert started == [task["id"]]
    assert pump.call_count == 1
    service.stateChanged.emit()
    assert pump.call_count == 1


def test_updater_queue_scheduling_gate_does_not_block_check_only(backend, monkeypatch):
    service = backend._tool_updates
    pending = []
    monkeypatch.setattr(service, "_prepare_record", lambda key: True)
    monkeypatch.setattr(service, "_dispatch", lambda work, finish: pending.append(finish))
    started = []
    monkeypatch.setattr(backend._coordinator, "start_task", lambda task: started.append(task["id"]) or True)
    task = backend._queue.enqueue(DownloadTask(url="https://www.youtube.com/watch?v=AAAAAAAAAAA", site="youtube"))
    service.checkTool("yt-dlp")
    assert service.busy and not service.updating
    assert not backend._queue.scheduling_blocked
    assert backend._queue.pump() == [task["id"]]
    pending[0]([])
    assert started == [task["id"]]


def test_record_generation_blocks_a_after_b_and_close(backend, monkeypatch):
    calls = []
    monkeypatch.setattr(backend._record_service, "refresh", lambda *args: calls.append(args))
    backend._playlist_inspector_open = True
    backend._playlist_result = payload()
    backend._playlist_model.set_result(payload())
    backend.refreshPlaylistRecords()
    old = backend._record_generation
    backend.refreshPlaylistRecords()
    backend._playlist_records_completed(old, {"records": records(), "archive_state": "loaded"})
    assert backend._playlist_model.recordedCount == 0
    backend._playlist_records_completed(backend._record_generation, {"records": records(), "archive_state": "loaded"})
    assert backend._playlist_model.recordedCount == 1
    backend.closePlaylistInspector()
    backend._playlist_records_completed(backend._record_generation - 1, {"records": records()})
    assert backend._playlist_model.totalCount == 0
    assert calls[0][2].endswith("archive_youtube.txt")


def test_completion_refresh_keeps_search_selection_and_uses_effective_path(backend, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(backend._record_service, "refresh", lambda *args: calls.append(args))
    backend._settings_model.advanced.archive_directory = str(tmp_path / "effective")
    backend._playlist_inspector_open = True
    backend._playlist_result = payload()
    backend._playlist_model.set_result(payload())
    backend._playlist_model.setSelected("1", True)
    backend._playlist_model.setSearchText("outside")
    task = backend._queue.enqueue(DownloadTask(url="https://www.youtube.com/watch?v=AAAAAAAAAAA", site="youtube"))
    backend._apply_queue_event("skipped", dict(task, status="skipped"))
    QTest.qWait(220)
    assert len(calls) == 1
    assert calls[0][2] == str(tmp_path / "effective" / "archive_youtube.txt")
    backend._playlist_records_completed(backend._record_generation, {"records": records(), "archive_state": "loaded"})
    assert backend._playlist_model.searchText == "outside"
    assert backend._playlist_model.hiddenSelectedCount == 1


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
def test_playlist_index_display_preserves_four_digits(backend, qapp, theme):
    backend._settings_model.general.theme = theme
    indices = [1, 999, 1000, 1687]
    data = normalize_playlist_payload({"_type": "playlist", "id": "PLTEST", "entries": [
        {"id": chr(65 + offset) * 11, "playlist_index": index, "title": f"Entry {index}"}
        for offset, index in enumerate(indices)
    ]}).to_dict()
    backend._playlist_result = data
    backend._playlist_model.set_result(data)
    backend._playlist_inspector_open = True
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(Path(__file__).parents[1] / "src/mediadock/qml/Main.qml")))

    def texts(item):
        yield item.property("text")
        for child in item.childItems():
            yield from texts(child)

    try:
        assert engine.rootObjects(), warnings
        window = engine.rootObjects()[0]
        QTest.qWait(80)
        popup = window.findChild(QObject, "playlistInspector")
        labels = list(texts(popup.property("contentItem")))
        assert all(label in labels for label in ["001", "999", "1000", "1687"])
        assert "000" not in labels and "687" not in labels
        backend._playlist_model.selectAll()
        assert [entry["playlist_index"] for entry in backend._playlist_model.selected_entries()] == indices
        assert not warnings
    finally:
        dispose_qml_engine(engine)


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
def test_task_details_qml_plain_text_long_layout_and_deleted_task(backend, qapp, tmp_path, theme):
    backend._settings_model.general.theme = theme
    task = backend._queue.enqueue(DownloadTask(url="https://www.youtube.com/watch?v=AAAAAAAAAAA", site="youtube",
                                   title="<b>plain text</b>" + "长标题" * 150, quality="1080p", container="mp4"))
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(Path(__file__).parents[1] / "src/mediadock/qml/Main.qml")))
    try:
        assert engine.rootObjects(), warnings
        window = engine.rootObjects()[0]
        window.setProperty("width", 720)
        QTest.qWait(80)
        from test_bt_tracker_selection_qml import click
        click(window, visual_child(window.contentItem(), "taskMoreButton"), qapp)
        click(window, visual_child(window.contentItem(), "taskDetailsButton"), qapp)
        QTest.qWait(60)
        dialog = window.findChild(QObject, "taskDetailsDialog")
        assert dialog is not None and dialog.property("visible")
        assert backend.taskDetails["task_id"] == task["id"]
        assert window.grabWindow().save(str(tmp_path / "task-details.png"))
        backend._queue.remove(task["id"])
        qapp.processEvents()
        assert not backend.taskDetails.get("task_id")
        assert not dialog.property("visible")
        assert not warnings
    finally:
        dispose_qml_engine(engine)


@pytest.mark.parametrize("theme", [Theme.LIGHT, Theme.DARK])
def test_playlist_record_controls_render_and_keep_hidden_selection(backend, qapp, tmp_path, theme):
    backend._settings_model.general.theme = theme
    backend._playlist_result = {**payload(), "is_mix": True, "warning": "RD Mix 是本次解析快照"}
    backend._playlist_model.set_result(backend._playlist_result)
    backend._playlist_model.update_records(records())
    backend._playlist_model.setSelected("2", True)
    backend._playlist_model.setSearchText("match")
    backend._playlist_inspector_open = True
    backend._record_summary = "下载记录：已载入"
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(Path(__file__).parents[1] / "src/mediadock/qml/Main.qml")))
    try:
        assert engine.rootObjects(), warnings
        window = engine.rootObjects()[0]
        QTest.qWait(100)
        popup = window.findChild(QObject, "playlistInspector")
        assert popup.property("visible")
        button = window.findChild(QObject, "selectUndownloadedButton")
        assert button.property("text") == "仅选择当前结果中未下载"
        button.click()
        assert backend._playlist_model.hiddenSelectedCount == 1
        assert backend._playlist_model.selectedCount == 2
        QTest.qWait(30)
        assert window.grabWindow().save(str(tmp_path / "playlist-records.png"))
        assert not warnings
    finally:
        dispose_qml_engine(engine)
