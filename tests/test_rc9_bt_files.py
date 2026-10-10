"""Same-task file operations, native ACK boundaries and incremental projection."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from threading import Event, Thread
import time

import pytest
from PySide6.QtCore import QObject, QPointF
from PySide6.QtTest import QSignalSpy

from mediadock.app import dispose_qml_engine
from mediadock.core.bt_transfer import make_bt_task
from mediadock.core.recovery_intent import USER_START_HOLD
from mediadock.models.enums import Theme
from mediadock.services.task_queue import TaskQueue, InvalidTaskTransition
from mediadock.ui.bt_file_model import BtFileModel
from mediadock.services.bt_engine import BtAttempt
from test_bt_core import metadata
from test_aria2_ui import backend, qapp
from test_workspace_ui import scene
from test_bt_tracker_selection_qml import settle


def operation(revision=1):
    return {'id': 'a' * 32, 'revision': revision, 'priorities': [4, 7], 'kind': 'priorities', 'phase': 'pausing'}


def test_file_operation_admission_ack_and_restart_contract(backend, tmp_path):
    queue = backend._queue.queue_for('bt')
    queue.process_manager = None
    task = queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback'), start=False)
    original = queue.get_task(task['id'])['raw_options']['bt']
    queue.prepare_bt_files(task['id'], operation())
    with pytest.raises(InvalidTaskTransition, match='不能删除'):
        queue.remove(task['id'])
    with pytest.raises(InvalidTaskTransition, match='文件操作'):
        queue.start(task['id'])
    assert queue.pump() == []
    queue.admit_bt_files(task['id'], 'a' * 32)
    assert queue.running_ids == {task['id']}
    with pytest.raises(InvalidTaskTransition):
        queue.admit_bt_files(task['id'], 'a' * 32)
    assert queue.get_task(task['id'])['raw_options']['bt']['priorities'] == [4, 0]
    receipt = {'file_progress': [100, 0], 'file_transferred': [100, 0]}
    finished = queue.finish_bt_files(task['id'], 'a' * 32, accepted=receipt)
    assert finished['status'] == 'paused' and not queue.running_ids
    bt = finished['raw_options']['bt']
    assert bt['priorities'] == [4, 7] and bt['file_revision'] == 1
    assert bt['hashes'] == original['hashes'] and bt['root'] == original['root']
    assert not bt.get('file_operation') and queue.pump() == []
    reopened = TaskQueue(backend._database, queue_kind='bt', auto_resume=True)
    assert reopened.get_task(task['id'])['status'] == 'paused'
    assert reopened.get_task(task['id'])['raw_options']['bt']['priorities'] == [4, 7]
    assert reopened.pump() == []


def test_file_ack_save_failure_retains_old_priorities_and_slot(backend, tmp_path, monkeypatch):
    queue = backend._queue.queue_for('bt'); queue.process_manager = None
    task = queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback'), start=False)
    queue.prepare_bt_files(task['id'], operation()); queue.admit_bt_files(task['id'], 'a' * 32)
    before = queue.get_task(task['id'])
    persist = queue._persist
    monkeypatch.setattr(queue, '_persist', lambda _: (_ for _ in ()).throw(OSError('owned disk failure')))
    with pytest.raises(OSError):
        queue.finish_bt_files(task['id'], 'a' * 32, accepted={'file_progress': [100, 0], 'file_transferred': [100, 0]})
    assert queue.get_task(task['id']) == before and queue.running_ids == {task['id']}
    monkeypatch.setattr(queue, '_persist', persist)
    queue.finish_bt_files(task['id'], 'a' * 32, accepted={'file_progress': [100, 0], 'file_transferred': [100, 0]})
    assert not queue.running_ids


def test_interrupted_file_operation_never_auto_recovers_as_download(backend, tmp_path):
    queue = backend._queue.queue_for('bt'); queue.process_manager = None
    task = queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback'), start=False)
    queue.prepare_bt_files(task['id'], operation()); queue.admit_bt_files(task['id'], 'a' * 32)
    queue.pause(task['id'], exit_token='b' * 32, schedule=False)
    assert not queue.normal_exit_ids('b' * 32)
    restored = TaskQueue(backend._database, queue_kind='bt', auto_resume=True)
    assert restored.get_task(task['id'])['status'] == 'paused' and not restored.pump()
    assert restored.get_task(task['id'])['raw_options']['bt']['file_operation']['phase'] == 'interrupted'


def test_cancel_file_operation_preserves_existing_files_and_priority(backend, tmp_path):
    queue = backend._queue.queue_for('bt'); queue.process_manager = None
    task = queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback'), start=False)
    target = Path(task['output_path']) / 'folder/a.bin'; target.parent.mkdir(); target.write_bytes(b'owned')
    queue.prepare_bt_files(task['id'], operation())
    with pytest.raises(InvalidTaskTransition):
        queue.finish_bt_files(task['id'], 'stale')
    queue.finish_bt_files(task['id'], 'a' * 32, message='cancelled')
    assert target.read_bytes() == b'owned'
    assert queue.get_task(task['id'])['raw_options']['bt']['priorities'] == [4, 0]


def test_file_model_does_not_reset_on_progress_and_rejects_stale_selection(qapp):
    model = BtFileModel(); model.reset(metadata()['files'])
    changes, resets = QSignalSpy(model.dataChanged), QSignalSpy(model.modelReset)
    model.update_progress([50, 0], [64, 0], True)
    count = changes.count()
    model.update_progress([50, 0], [64, 0], True)
    assert changes.count() == count and resets.count() == 0
    assert model.setPriority('folder/b.bin', 0, model.generation)
    row = next(i for i, n in enumerate(model.rows) if n['key'] == 'folder/b.bin')
    model.update_progress([50, 200], [64, 200], True)
    assert model.data(model.index(row), next(k for k, v in model.roles.items() if v == b'fileState')) == '不下载'
    assert not model.setPriority('folder/b.bin', 7, model.generation - 1)
    choices = list(model.choices); model.toggleExpanded('folder', model.generation)
    assert model.choices == choices


@pytest.mark.parametrize('theme', [Theme.LIGHT, Theme.DARK])
def test_existing_task_files_window_is_independent_resizable_and_fixed_footer(backend, qapp, tmp_path, theme):
    backend._settings_model.general.theme = theme
    meta = metadata()
    meta['files'] = [{'index': i, 'path': '目录/' + f'{i:02d}-中文_日本語_long_file.bin', 'size': 32768, 'pad': False, 'symlink': False} for i in range(47)]
    task = backend._queue.enqueue(make_bt_task(meta, str(tmp_path), [4] + [0] * 46, 'loopback'), start=False)
    engine, main, warnings = scene(backend)
    try:
        assert backend.btController.openFiles(task['id']); settle(qapp)
        window = main.findChild(QObject, 'btFilesWindow')
        assert window.isVisible() and window.transientParent() is main
        window.resize(680, 450); settle(qapp)
        files = main.findChild(QObject, 'btManagedFiles')
        assert files.window() is window and files.property('reuseItems')
        files.setProperty('contentY', 9999); settle(qapp)
        for name in ('btApplyFiles', 'btRecheckFiles', 'btCancelFileOperation'):
            item = main.findChild(QObject, name)
            point = item.mapToScene(QPointF(0, 0))
            assert 0 <= point.x() <= window.width() - item.width()
            assert 0 <= point.y() <= window.height() - item.height()
        window.close(); settle(qapp)
        assert not backend.btController._files_task
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


def test_active_task_waits_for_old_attempt_stop_and_ignores_late_events(backend, tmp_path, monkeypatch):
    engine = backend.btController
    queue = backend._queue.queue_for('bt')
    queue.process_manager = SimpleNamespace(is_running=engine.is_running, stop_task=engine.stop_task,
                                             admission_reason=engine.admission_reason)
    task = queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback'), start=False)
    old = BtAttempt(task['id'], 1, deepcopy(task['raw_options']['bt']))
    engine.attempts[task['id']] = old
    queue._running.add(task['id'])
    engine.openFiles(task['id'])
    calls = []
    monkeypatch.setattr(engine, '_start_files', lambda identity: calls.append((identity, queue.running_ids)))
    assert engine.applyFiles(task['id'], 0, 'priorities')
    assert old.stop.is_set() and queue.running_ids == {task['id']} and not calls
    assert not engine.applyFiles(task['id'], 0, 'priorities')
    engine._apply(old, 'stopped', {'stop': {'stopped': True, 'resume_saved': True}, 'finished': False, 'error': '', 'latest': None})
    assert calls == [(task['id'], frozenset())]
    before = queue.get_task(task['id'])
    engine._apply(old, 'progress', {'downloaded': 9999})
    assert queue.get_task(task['id']) == before
    assert queue.task_count == 1


def test_engine_persistence_retry_does_not_launch_a_new_writer(backend, tmp_path, monkeypatch):
    engine = backend.btController
    queue = backend._queue.queue_for('bt'); queue.process_manager = None
    task = queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback'), start=False)
    queue.prepare_bt_files(task['id'], operation()); queue.admit_bt_files(task['id'], 'a' * 32)
    engine._file_pending[task['id']] = operation()
    engine._file_receipts[task['id']] = {'accepted': {'file_progress': [100, 0], 'file_transferred': [100, 0]}, 'message': ''}
    engine.openFiles(task['id'])
    real = queue._persist
    monkeypatch.setattr(queue, '_persist', lambda _: (_ for _ in ()).throw(OSError('owned disk failure')))
    engine._finish_files(task['id'])
    assert queue.running_ids == {task['id']} and task['id'] in engine._file_receipts
    assert not engine.attempts and engine.fileManagementState['can_retry_save']
    monkeypatch.setattr(queue, '_persist', real)
    assert engine.applyFiles(task['id'], 0, 'priorities')
    assert not engine.attempts and not queue.running_ids and task['id'] not in engine._file_receipts
    assert queue.get_task(task['id'])['raw_options']['bt']['priorities'] == [4, 7]


def test_late_file_result_does_not_change_another_tasks_open_window(backend, tmp_path):
    engine = backend.btController
    queue = backend._queue.queue_for('bt'); queue.process_manager = None
    first = queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback'), start=False)
    other_meta = metadata(); other_meta['hashes'] = {'v1': 'a' * 40}
    held = make_bt_task(other_meta, str(tmp_path), [4, 0], 'loopback')
    held['raw_options'][USER_START_HOLD] = True
    second = queue.enqueue(held, start=False)
    queue.prepare_bt_files(first['id'], operation()); queue.admit_bt_files(first['id'], 'a' * 32)
    engine._file_pending[first['id']] = operation()
    engine._file_receipts[first['id']] = {'accepted': {'file_progress': [100, 0], 'file_transferred': [100, 0]}, 'message': ''}
    assert engine.openFiles(second['id'])
    before = deepcopy(engine.fileManagementState)
    engine._finish_files(first['id'])
    assert engine.fileManagementState == before
    assert engine.managed_files.choices == [4, 0]


def test_maintenance_thread_launch_failure_releases_only_confirmed_unused_slot(backend, tmp_path, monkeypatch):
    import mediadock.services.bt_engine as module
    engine = backend.btController
    queue = backend._queue.queue_for('bt'); queue.process_manager = None
    task = queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback'), start=False)
    queue.prepare_bt_files(task['id'], operation())
    engine._file_pending[task['id']] = operation()
    fake = SimpleNamespace(ident=None, start=lambda: (_ for _ in ()).throw(RuntimeError('owned launch failure')))
    with monkeypatch.context() as owned_patch:
        owned_patch.setattr(module, 'Thread', lambda **_: fake)
        engine._start_files(task['id'])
    assert not engine.attempts and not queue.running_ids
    assert queue.get_task(task['id'])['status'] == 'paused'
    assert queue.get_task(task['id'])['raw_options']['bt']['priorities'] == [4, 0]


def test_task_cancel_before_old_stop_ack_does_not_start_maintenance(backend, tmp_path, monkeypatch):
    engine = backend.btController
    queue = backend._queue.queue_for('bt')
    queue.process_manager = SimpleNamespace(is_running=engine.is_running, stop_task=engine.stop_task,
        prepare_stop=engine.prepare_stop, admission_reason=engine.admission_reason)
    task = queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback'), start=False)
    old = BtAttempt(task['id'], 1, deepcopy(task['raw_options']['bt']))
    engine.attempts[task['id']] = old; queue._running.add(task['id'])
    assert engine.openFiles(task['id'])
    engine.managed_files.choices = [4, 7]
    assert engine.applyFiles(task['id'], 0, 'priorities')
    queue.cancel(task['id'])
    assert queue.running_ids == {task['id']} and engine._file_pending[task['id']]['cancelled']
    monkeypatch.setattr(queue, 'admit_bt_files', lambda *_: pytest.fail('cancelled task admitted'))
    engine._apply(old, 'stopped', {'stop': {'stopped': True, 'resume_saved': True},
        'finished': False, 'error': '', 'latest': None})
    saved = queue.get_task(task['id'])
    assert saved['status'] == 'cancelled' and saved['raw_options']['bt']['priorities'] == [4, 0]
    assert not saved['raw_options']['bt'].get('file_operation')
    assert not queue.running_ids and not engine.attempts and not engine._file_pending
    reopened = TaskQueue(backend._database, queue_kind='bt', auto_resume=True)
    assert reopened.get_task(task['id'])['status'] == 'cancelled' and not reopened.pump()


def test_committed_file_ack_is_not_retried_when_following_pump_fails(backend, tmp_path, monkeypatch):
    engine = backend.btController
    queue = backend._queue.queue_for('bt'); queue.process_manager = None
    task = queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback'), start=False)
    queue.prepare_bt_files(task['id'], operation()); queue.admit_bt_files(task['id'], 'a' * 32)
    engine._file_pending[task['id']] = operation()
    engine._file_receipts[task['id']] = {'accepted': {'file_progress': [100, 0], 'file_transferred': [100, 0]}, 'message': ''}
    engine.openFiles(task['id']); warnings = []
    engine.toastRequested.connect(warnings.append)
    monkeypatch.setattr(queue, 'pump', lambda **_: (_ for _ in ()).throw(OSError('owned later admission failure')))
    engine._finish_files(task['id'])
    saved = queue.get_task(task['id'])
    assert saved['raw_options']['bt']['priorities'] == [4, 7] and saved['raw_options']['bt']['file_revision'] == 1
    assert not saved['raw_options']['bt'].get('file_operation') and not queue.running_ids
    assert not engine._file_receipts and not engine._file_pending and not engine.fileManagementState['can_retry_save']
    assert warnings == ['文件操作结果已保存；后续队列调度失败，请稍后重试。']


def test_tracker_edits_are_saved_but_never_sent_to_maintenance(backend, tmp_path):
    engine = backend.btController
    queue = backend._queue.queue_for('bt'); queue.process_manager = None
    meta = metadata(); meta['trackers'] = [{'url': 'http://127.0.0.1:8081/announce', 'tier': 0}]
    task = queue.enqueue(make_bt_task(meta, str(tmp_path), [4, 0], 'loopback'), start=False)
    queue.prepare_bt_files(task['id'], operation()); queue.admit_bt_files(task['id'], 'a' * 32)
    attempt = BtAttempt(task['id'], 1, deepcopy(task['raw_options']['bt']), file_operation=operation())
    engine.attempts[task['id']] = attempt
    try:
        assert engine.editTracker(task['id'], 'add', '', 'http://127.0.0.1:8082/announce')
        assert queue.get_task(task['id'])['raw_options']['bt']['trackers']['revision'] == 1
        assert attempt.tracker_config is None and not engine.announceTrackers(task['id'])
        assert '文件维护期间不通告' in engine.tracker_snapshot(task['id'])['application']
    finally:
        engine.attempts.pop(task['id'])


@pytest.mark.parametrize('traffic', [None, {'payload_download': 1, 'payload_upload': 0},
    {'payload_download': 0, 'payload_upload': 1}, {'payload_download': 0, 'payload_upload': 0}])
def test_product_maintenance_ack_requires_final_stop_zero_payload(backend, tmp_path, monkeypatch, traffic):
    engine = backend.btController; events, requests = [], []
    bt = make_bt_task(metadata(), str(tmp_path), [4, 7], 'loopback')['raw_options']['bt']
    latest = {'error': '', 'complete': False, 'file_operation_complete': True,
              'file_priorities': [4, 7], 'payload': 0, 'payload_upload': 0}
    receipt = {'stopped': True, 'resume_saved': True, 'error': ''}
    if traffic is not None:
        receipt['traffic'] = traffic
    def request(op, *args):
        requests.append(op)
        return latest if op == 'status' else {}
    owner = SimpleNamespace(request=request, add_converged=lambda *args: None,
                            stop_converged=lambda *args: receipt)
    with monkeypatch.context() as patch:
        patch.setattr(engine, 'owner', owner)
        patch.setattr(engine, '_sync_limits', lambda _: None)
        patch.setattr(engine, 'emit_event', lambda token, kind, value: events.append((kind, value)))
        attempt = BtAttempt('abc', 1, bt, file_operation=operation())
        attempt.tracker_config = {'revision': 99}; attempt.announce_revision = 99
        engine._run(attempt)
    stopped = next(value for kind, value in events if kind == 'stopped')
    assert stopped['finished'] is (traffic == {'payload_download': 0, 'payload_upload': 0})
    assert ('零传输' in stopped['error']) is (traffic != {'payload_download': 0, 'payload_upload': 0})
    assert requests == ['hello', 'status']


@pytest.mark.parametrize('uncertain', [{'stopped': False}, {}, {'stopped': False, 'error': 'owned unconfirmed error'}])
def test_unconfirmed_maintenance_stop_retains_attempt_and_permit_until_positive_ack(backend, qapp, tmp_path, monkeypatch, uncertain):
    engine = backend.btController; queue = backend._queue.queue_for('bt')
    queue.process_manager = SimpleNamespace(is_running=engine.is_running, stop_task=engine.stop_task,
        prepare_stop=engine.prepare_stop, admission_reason=engine.admission_reason)
    task = queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback'), start=False)
    queue.prepare_bt_files(task['id'], operation()); queue.admit_bt_files(task['id'], 'a' * 32)
    engine._file_pending[task['id']] = operation()
    bt = deepcopy(queue.get_task(task['id'])['raw_options']['bt']); bt['priorities'] = [4, 7]; bt['attempt'] = 1
    queue.update_bt(task['id'], {**bt, 'priorities': [4, 0]})
    attempt = BtAttempt(task['id'], 1, bt, file_operation=operation())
    engine.attempts[task['id']] = attempt
    attempted = Event(); stops = []
    latest = {'error': '', 'complete': False, 'file_operation_complete': True,
        'file_priorities': [4, 7], 'payload': 0, 'payload_upload': 0,
        'file_progress': [100, 0], 'file_transferred': [100, 0], 'file_verified': True}
    def stopped(*args):
        stops.append(1)
        if len(stops) == 1:
            attempted.set()
            return uncertain
        return {'stopped': True, 'resume_saved': True, 'error': '',
                'traffic': {'payload_download': 0, 'payload_upload': 0}}
    owner = SimpleNamespace(request=lambda op, *args: latest if op == 'status' else {},
        add_converged=lambda *args: None, stop_converged=stopped)
    with monkeypatch.context() as patch:
        patch.setattr(engine, 'owner', owner); patch.setattr(engine, '_sync_limits', lambda _: None)
        thread = Thread(target=engine._run, args=(attempt,), daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and queue.get_task(task['id'])['error_code'] != 'bt_stop_uncertain':
                settle(qapp)
            assert attempted.is_set() and len(stops) == 1
            assert engine.attempts[task['id']] is attempt and queue.running_ids == {task['id']}
            saved = queue.get_task(task['id'])
            assert saved['error_code'] == 'bt_stop_uncertain' and saved['raw_options']['bt']['priorities'] == [4, 0]
            with pytest.raises(InvalidTaskTransition):
                queue.admit_bt_files(task['id'], 'a' * 32)
            assert task['id'] not in engine._file_receipts
            engine.stop_task(task['id'])  # Explicit retry of stop confirmation.
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and task['id'] in engine.attempts:
                settle(qapp)
            assert not engine.attempts and not queue.running_ids and len(stops) == 2
            assert queue.get_task(task['id'])['raw_options']['bt']['priorities'] == [4, 7]
        finally:
            attempt.retry_stop.set(); thread.join(3)
            assert not thread.is_alive()
