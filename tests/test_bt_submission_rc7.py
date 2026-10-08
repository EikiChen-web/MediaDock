from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from threading import Event
import time

import pytest

from mediadock.core.bt_transfer import make_bt_task, discard_empty_reservation, verify_root
from mediadock.services.database import Database
from mediadock.services.task_queue import TaskQueue
from test_aria2_ui import backend, qapp
from test_bt_core import metadata


def ready(controller):
    value = metadata()
    value['files'][0]['path'] = 'Owned/' + 'a' * 90 + '/' + 'b' * 93 + '.bin'
    controller.preview = value
    controller.preview_cancel.clear()
    controller.files.reset(value['files'])
    controller.stateChanged.emit()
    return value


def settle(qapp, controller):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        qapp.processEvents()
        if not controller.creating:
            qapp.processEvents()
            return
        time.sleep(.01)
    raise AssertionError('submission did not exit busy')


def test_long_safe_relative_path_creates_one_persisted_task(backend, qapp, tmp_path):
    controller = backend.btController
    value = ready(controller)
    assert len(value['files'][0]['path']) == 194
    assert controller.enqueue(str(tmp_path), False, 0, 0)
    settle(qapp, controller)
    tasks = backend._queue.queue_for('bt').tasks
    assert len(tasks) == 1
    task = tasks[0]
    assert len(str(Path(task['output_path']) / value['files'][0]['path'])) > 240
    verify_root(task['output_path'], task['id'], value['hashes'], value['files'])
    assert backend._database.get_task(task['id'])['raw_options']['bt']['files'] == value['files']
    assert backend._workspace_models['bt'].task(task['id'])['id'] == task['id']
    assert set(p.name for p in Path(task['output_path']).iterdir()) == {'.mediadock-owner.json'}
    assert controller.submission['phase'] == 'workspace_visible'
    assert all(value['hashes']['v1'] not in str(row) and str(tmp_path) not in str(row)
               for row in controller.submission_trace)
    assert not controller.enqueue(str(tmp_path), True, 0, 0)
    assert len(backend._queue.queue_for('bt').tasks) == 1


@pytest.mark.parametrize('failure', ['directory', 'zero', 'blocked', 'stale', 'profile'])
def test_rejected_submission_retains_selection_and_feedback(backend, qapp, tmp_path, failure):
    controller = backend.btController
    ready(controller)
    destination = tmp_path
    if failure == 'directory': destination = tmp_path / 'absent'
    if failure == 'zero': controller.files.selectAll(False)
    if failure == 'blocked': controller.blocked = lambda: True
    if failure == 'stale': controller.preview = None
    if failure == 'profile':
        from mediadock.core.bt_network import new_profile
        controller.preview['profile'] = new_profile('direct', consent=True)
    choices = list(controller.files.choices)
    controller.enqueue(str(destination), False, 0, 0)
    settle(qapp, controller)
    assert not backend._queue.queue_for('bt').tasks
    assert not list(tmp_path.glob('MediaDock-BT-*'))
    assert controller.files.choices == choices
    assert controller.submission['result'] == 'FAIL'
    assert controller.message and not controller.creating


def test_double_click_and_cancelled_late_reservation(backend, qapp, tmp_path, monkeypatch):
    import mediadock.services.bt_engine as module
    controller = backend.btController
    ready(controller)
    entered, release = Event(), Event()
    real_make = module.make_bt_task
    def delayed(*args):
        entered.set()
        assert release.wait(3)
        return real_make(*args)
    monkeypatch.setattr(module, 'make_bt_task', delayed)
    assert controller.enqueue(str(tmp_path), False, 0, 0)
    assert entered.wait(2)
    operation = controller.submission['operation_id']
    assert not controller.enqueue(str(tmp_path), True, 0, 0)
    assert controller.submission['operation_id'] == operation
    controller.cancelPreview()
    release.set()
    settle(qapp, controller)
    assert not backend._queue.queue_for('bt').tasks
    assert not list(tmp_path.glob('MediaDock-BT-*'))
    assert '取消' in controller.message


def test_register_failure_rolls_back_database_queue_and_fresh_root(backend, qapp, tmp_path, monkeypatch):
    controller = backend.btController
    ready(controller)
    queue = backend._queue.queue_for('bt')
    register = queue._register_task
    def failed(record):
        register(record)
        raise RuntimeError('injected registration failure')
    monkeypatch.setattr(queue, '_register_task', failed)
    assert controller.enqueue(str(tmp_path), False, 0, 0)
    settle(qapp, controller)
    assert not queue.tasks and not backend._database.list_tasks()
    assert not list(tmp_path.glob('MediaDock-BT-*'))
    assert controller.preview is not None and controller.files.choices == [4, 4]
    assert controller.submission['result'] == 'FAIL'


def test_commit_failure_rolls_back_registered_task(tmp_path, monkeypatch):
    database = Database(tmp_path / 'atomic.db')
    connection = database.connection
    @contextmanager
    def failed(*, write=False):
        with connection(write=write) as value:
            yield value
            if write: raise RuntimeError('injected commit failure')
    monkeypatch.setattr(database, 'connection', failed)
    queue = TaskQueue(database)
    with pytest.raises(RuntimeError):
        queue.enqueue({'id': 'atomic-owned', 'url': 'https://example.test/owned'})
    assert not queue.tasks and not database.list_tasks()


def test_model_failure_resynchronizes_same_persisted_identity(backend, qapp, tmp_path, monkeypatch):
    controller = backend.btController
    ready(controller)
    model = backend._workspace_models['bt']
    monkeypatch.setattr(model, 'apply_event', lambda *_: (_ for _ in ()).throw(RuntimeError('injected model failure')))
    assert controller.enqueue(str(tmp_path), False, 0, 0)
    settle(qapp, controller)
    task = backend._queue.queue_for('bt').tasks[0]
    assert model.task(task['id'])['id'] == task['id']
    assert backend._database.get_task(task['id'])['id'] == task['id']
    assert len(backend._database.list_tasks()) == 1


def test_reservation_cleanup_never_deletes_content_or_wrong_owner(tmp_path):
    task = make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback')
    payload = Path(task['output_path']) / 'owned.bin'
    payload.write_bytes(b'owned')
    assert discard_empty_reservation(task) is False
    assert payload.read_bytes() == b'owned'
    wrong = deepcopy(task)
    wrong['id'] = 'another'
    with pytest.raises(ValueError, match='所有权'):
        discard_empty_reservation(wrong)
    assert payload.read_bytes() == b'owned'


@pytest.mark.parametrize('failure', ['open', 'partial_write'])
def test_marker_failure_removes_only_fresh_reservation(tmp_path, monkeypatch, failure):
    import mediadock.core.bt_transfer as module
    old = tmp_path / 'MediaDock-BT-historical'
    old.mkdir()
    (old / 'owned.bin').write_bytes(b'keep')
    if failure == 'open':
        real_open = Path.open
        def failed_open(path, *args, **kwargs):
            if path.name == '.mediadock-owner.json': raise PermissionError('injected marker open')
            return real_open(path, *args, **kwargs)
        monkeypatch.setattr(Path, 'open', failed_open)
    else:
        def failed_dump(value, stream):
            stream.write('{partial')
            raise OSError('injected partial marker write')
        monkeypatch.setattr(module.json, 'dump', failed_dump)
    with pytest.raises(OSError):
        make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback')
    assert list(tmp_path.iterdir()) == [old]
    assert (old / 'owned.bin').read_bytes() == b'keep'


def test_start_persistence_failure_keeps_visible_task_and_pending_status(backend, qapp, tmp_path, monkeypatch):
    controller = backend.btController
    ready(controller)
    queue = backend._queue.queue_for('bt')
    monkeypatch.setattr(queue, '_persist', lambda *_: (_ for _ in ()).throw(OSError('injected start persistence')))
    assert controller.enqueue(str(tmp_path), True, 0, 0)
    settle(qapp, controller)
    task = queue.tasks[0]
    assert task['status'] == 'pending' and task['raw_options']['bt']['phase'] == 'queued'
    assert not queue.running_ids and not controller.attempts
    assert backend._database.get_task(task['id'])['status'] == 'pending'
    assert backend._workspace_models['bt'].task(task['id'])['id'] == task['id']
    assert Path(task['output_path']).is_dir()
    assert controller.preview is None and not controller.creating
    assert '已加入队列' in controller.message and '启动请求失败' in controller.message
    assert controller.submission['phase'] == 'start_failed'
