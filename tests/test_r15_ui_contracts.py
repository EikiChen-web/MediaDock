"""R15 isolated UI/service regressions; no selector, network or real Host."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtTest import QSignalSpy

from mediadock.core.bt_transfer import make_bt_task
from mediadock.core.file_transfer import make_file_task
from mediadock.services.database import Database
from mediadock.services.task_queue import TaskQueue
from mediadock.ui.task_model import TaskListModel
from test_aria2_ui import backend, qapp
from test_bt_core import metadata
from test_analysis_cancel_intent import manager, finish


def test_torrent_picker_initial_and_last_directory_are_data_bound(backend, monkeypatch, tmp_path):
    from mediadock.services import bt_engine
    first = backend._data_dir/'bt-import'
    child = first/'chosen'; child.mkdir(parents=True)
    selected = child/'self-owned.torrent'; selected.write_bytes(b'inert metainfo')
    calls = []
    def choose(_parent, _title, directory, _filter):
        calls.append(Path(directory)); return str(selected), ''
    monkeypatch.setattr(bt_engine.QFileDialog, 'getOpenFileName', choose)
    assert backend.btController.chooseTorrent() == str(selected)
    assert calls == [first]
    assert backend._settings_service.get('bt_import_directory') == 'bt-import/chosen'
    from mediadock.services.settings_service import SettingsService
    assert SettingsService(backend._settings_service.path).get('bt_import_directory') == 'bt-import/chosen'
    assert backend.btController.chooseTorrent() == str(selected)
    assert calls[-1] == child
    backend._settings_service.set('bt_import_directory', 'C:/unrelated/AppData/old', save=True)
    backend.btController.chooseTorrent(); assert calls[-1] == first


def test_torrent_picker_unwritable_preference_fallback_and_no_home(backend, monkeypatch):
    from mediadock.services import bt_engine
    first = backend._data_dir/'bt-import'; first.mkdir(exist_ok=True)
    missing = first/'stale'; missing.mkdir(); missing.rmdir()
    backend._settings_service.set('bt_import_directory', 'bt-import/stale')
    calls = []
    monkeypatch.setattr(bt_engine.QFileDialog, 'getOpenFileName', lambda *args: (calls.append(args[2]) or '', ''))
    backend.btController.chooseTorrent(); assert calls[-1] == str(first)
    # Permission failure is confined to this own-data writeability probe.
    monkeypatch.setattr(bt_engine.tempfile, 'TemporaryFile', lambda **_: (_ for _ in ()).throw(PermissionError('owned denied')))
    calls.clear(); assert backend.btController.chooseTorrent() == ''
    assert calls == [] and '目录' in backend.btController.message


def test_torrent_preference_permission_failure_does_not_discard_selection(backend, monkeypatch):
    from mediadock.services import bt_engine
    selected = backend._data_dir/'bt-import'/'owned.torrent'
    selected.parent.mkdir(exist_ok=True); selected.write_bytes(b'inert')
    monkeypatch.setattr(bt_engine.QFileDialog, 'getOpenFileName', lambda *args: (str(selected), ''))
    backend.btController._save_import_directory = lambda _: (_ for _ in ()).throw(PermissionError('owned denied'))
    assert backend.btController.chooseTorrent() == str(selected)


@pytest.mark.parametrize('attempt', [1, 2])
def test_404_analysis_is_not_reported_as_a_download(backend, attempt):
    backend._log.clear()
    backend._analyzer._on_stderr('ERROR: HTTP Error 404: Not Found')
    failed = QSignalSpy(backend._analyzer.analysisFailed)
    backend._analyzer._on_finished(1, 0)
    assert failed.count() == 1
    message = failed.at(0)[1]
    assert '分析失败' in message and '下载失败' not in message and '404' in message
    assert backend.logsText.count('ERROR: HTTP Error 404: Not Found') == 1
    assert not backend._queue.tasks


def test_two_explicit_analysis_retries_reset_failure_and_preserve_cancel(manager, qapp):
    from mediadock.core.analyzer import MediaAnalyzer
    from mediadock.core.process_manager import ProcessSpec
    analyzer = MediaAnalyzer(process_manager=manager)
    failures, logs, cancelled = [], [], []
    analyzer.analysisFailed.connect(lambda *args: failures.append(args))
    analyzer.logLine.connect(logs.append)
    analyzer.analysisCancelled.connect(lambda: cancelled.append(True))
    for _ in range(2):
        analyzer.analyze('https://example.invalid/inert', command=ProcessSpec.create('not-executed', []))
        manager._process.stderr = b'ERROR: HTTP Error 404: Not Found\n'
        manager._process.readyReadStandardError.emit()
        finish(manager, 1)
    assert len(failures) == 2 and len(logs) == 2
    assert all('分析失败' in row[1] and '下载失败' not in row[1] for row in failures)
    analyzer.analyze('https://example.invalid/inert', command=ProcessSpec.create('not-executed', []))
    assert analyzer.cancel() is True
    finish(manager, 1)
    assert cancelled == [True] and len(failures) == 2


@pytest.mark.parametrize('choices,expected', [([0, 0, 0], 0), ([4, 0, 0], 1), ([4, 7, 0], 2)])
def test_parent_check_state_ignores_pad_and_handles_no_selection(choices, expected):
    from mediadock.ui.bt_file_model import BtFileModel
    files = deepcopy(metadata()['files'])
    files.append(dict(index=2, path='folder/pad.bin', size=50, pad=True, symlink=False))
    model = BtFileModel(); model.reset(files)
    model.apply_priorities(choices, generation=model.generation)
    role = next(role for role, name in model.roleNames().items() if name == b'checkState')
    assert model.data(model.index(0), role) == expected


@pytest.mark.parametrize('kind', ['http', 'bt'])
def test_transfer_lifecycle_logs_are_bounded_deduplicated_and_private(backend, tmp_path, kind):
    source = (make_file_task('http://127.0.0.1/inert?token=fictional-private', str(tmp_path), 'owned.bin')
              if kind == 'http' else make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback'))
    task = backend._queue.enqueue(source, start=False)
    backend._log.clear()
    for state in ['downloading', 'paused', 'downloading', 'completed']:
        view = deepcopy(task); view['status'] = state
        view['title'] = 'C:/private/location https://private.invalid/?token=fictional-private'
        for _ in range(3): backend._apply_queue_event(state, view)
        for _ in range(20): backend._apply_queue_event('progress', view)
    text = backend.logsText
    assert len(text.splitlines()) == 4
    assert '已完成' in text and '已暂停' in text and '下载中' in text
    assert all(value not in text for value in ['private.invalid', 'fictional-private', 'C:/private', '127.0.0.1'])


def test_restored_or_file_watcher_records_do_not_fake_a_new_completion(backend, tmp_path):
    task = backend._queue.enqueue(make_file_task('http://127.0.0.1/inert', str(tmp_path), 'owned.bin'), start=False)
    backend._log.clear(); task['status'] = 'completed'
    backend._apply_queue_event('restored', task)
    backend._apply_queue_event('file_state', task)
    assert backend.logsText == ''


def test_disk_refresh_existing_flow_and_periodic_signal(backend, monkeypatch):
    from mediadock.ui.backend import SystemDiagnostics
    values = iter(['133.2 GiB', '130.1 GiB', '130.1 GiB'])
    reads = []
    def disk(path): reads.append(path); return next(values)
    monkeypatch.setattr(SystemDiagnostics, 'free_space_text', disk)
    backend._refresh_current_disk_free()
    changed = QSignalSpy(backend.stateChanged)
    assert backend._disk_refresh_timer.interval() >= 30_000
    backend._disk_refresh_timer.timeout.emit()
    assert backend.diskFreeText == '剩余 130.1 GiB' and changed.count() == 1
    backend._disk_refresh_timer.timeout.emit(); assert changed.count() == 1
    assert reads == [backend.currentDownloadDirectory] * 3


def test_estimated_total_persists_without_promoting_to_exact_size(tmp_path):
    db = Database(tmp_path/'isolated.db')
    try:
        queue = TaskQueue(db, queue_kind='video', auto_resume=False)
        task = queue.enqueue({'id': 'r15-progress', 'url': 'https://example.invalid/offline'}, start=False)
        queue.update_progress(task['id'], downloaded_bytes=1800000, total_bytes_estimate=1800000)
        queue.complete(task['id'], schedule=False)
        before = queue.get_task(task['id'])
        reopened = TaskQueue(db, queue_kind='video', auto_resume=False)
        after = reopened.get_task(task['id'])
        model = TaskListModel()
        assert before['total_bytes'] is None and after['total_bytes'] is None
        assert model._role_value(before, model.SizeTextRole) == model._role_value(after, model.SizeTextRole)
        assert after['total_bytes_estimate'] == 1800000
    finally:
        db.close()


@pytest.mark.parametrize('kind', ['video', 'http'])
@pytest.mark.parametrize('status', ['cancelled', 'failed', 'paused', 'completed', 'pending'])
def test_user_details_are_chinese_while_copy_retains_codes(qapp, tmp_path, kind, status):
    from mediadock.services.task_details import TaskDetailsService
    service = TaskDetailsService()
    task = (make_file_task('http://127.0.0.1/inert', str(tmp_path), 'owned.bin') if kind == 'http'
            else {'id': 'own-video', 'url': 'https://example.invalid/inert', 'raw_options': {}})
    task.update(status=status, error_code='unknown')
    try:
        service.open(task, '')
        snapshot = service.snapshot
        status_value = next(row['value'] for row in snapshot['basic'] if row['label'] == '状态')
        assert status_value != status and not status_value.isascii()
        assert 'unknown' not in str(snapshot['basic'])
        assert all(row['label'] not in {'GID', 'Attempt', 'ETA (s)'} for row in snapshot['requested'])
        assert snapshot['diagnostics']['status'] == status
        copied = service.diagnostic_markdown()
        assert status in copied and 'unknown' in copied
    finally: service.shutdown()


@pytest.mark.parametrize('group,value', [('bt_phase', 'unknown'), ('resume', 'loaded_rechecking'),
    ('tracker', 'retrying'), ('tracker', 'idle'), ('status', 'cancelled')])
def test_user_status_labels_and_safe_fallback(group, value):
    from mediadock.core.display_text import display_code
    assert value not in display_code(group, value)
    assert 'private.invalid' not in display_code(group, 'https://private.invalid/?secret=fictional')


@pytest.mark.parametrize('detail,hidden', [
    (r'C:\FictionalPrivate\owned.bin', 'FictionalPrivate'),
    (r'\\FictionalServer\share\owned.bin', 'FictionalServer'),
    ('https://fictional-private.invalid/owned', 'fictional-private.invalid'),
    ('Authorization: Bearer fictional-sensitive-value', 'fictional-sensitive-value'),
    ('Cookie: fictional-session-value', 'fictional-session-value')])
def test_json_diagnostic_copy_redacts_nested_failure_data(qapp, tmp_path, detail, hidden):
    from mediadock.services.task_details import TaskDetailsService
    from mediadock.core.file_transfer import NAMESPACE
    task = make_file_task('http://127.0.0.1/inert', str(tmp_path), 'owned.bin')
    task['raw_options'][NAMESPACE]['last_failure'] = {'category': 'http', 'code': 'unknown', 'detail': detail}
    service = TaskDetailsService()
    try:
        service.open(task, '')
        assert hidden not in service.diagnostic_markdown()
    finally: service.shutdown()
