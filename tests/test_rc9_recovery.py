"""Normal-exit intent differs from user pause, with three engine owners."""
from copy import deepcopy
from threading import Event
from uuid import uuid4

import pytest

from mediadock.core.bt_transfer import make_bt_task
from mediadock.core.file_transfer import make_file_task
from mediadock.services.settings_service import SettingsService
from test_bt_core import metadata
from test_ui_backend import make_backend, qapp
from test_workspace_queues import Engines
from test_aria2_http import until


class StoppingEngines(Engines):
    def stop_task(self, identity):
        super().stop_task(identity)
        self.active.discard(identity)


def bind_fake_engines(backend):
    engines = StoppingEngines()
    backend._queue.process_manager = engines
    for queue in backend._queue.queues.values():
        queue.process_manager = engines
    return engines


def add_three(backend, directory):
    tasks = [
        {'id': 'approved-video', 'url': 'https://example.test/video', 'proxy_mode': 'direct'},
        make_file_task('https://example.test/file.bin', str(directory), 'file.bin'),
        make_bt_task(metadata(), str(directory), [4, 0], 'loopback'),
    ]
    return [backend._queue.enqueue(task, start=True) for task in tasks]


def test_normal_gui_exit_recovers_only_interrupted_running_tasks(qapp, tmp_path, monkeypatch):
    first = make_backend(tmp_path, monkeypatch)
    engines = bind_fake_engines(first)
    running = add_three(first, tmp_path)
    user_paused = first._queue.enqueue({'id': 'user-paused', 'url': 'https://example.test/paused'})
    first._queue.pause(user_paused['id'])
    first._queue.enqueue({'id': 'never-started', 'url': 'https://example.test/not-started'})
    assert len(engines.active) == 3
    assert first._settings_model.general.restore_incomplete_tasks
    assert first.prepareExit()
    assert not engines.active

    second = make_backend(tmp_path, monkeypatch)
    restarted = bind_fake_engines(second)
    try:
        assert second._settings_model.general.restore_incomplete_tasks
        assert {second._queue.get_task(task['id'])['status'] for task in running} == {'pending'}
        assert second._queue.get_task('user-paused')['status'] == 'paused'
        assert second._queue.get_task('never-started')['status'] != 'downloading'
        assert not restarted.active  # First paint and owner initialization precede scheduling.
        second.uiReady()
        assert restarted.active == {task['id'] for task in running}
    finally:
        assert second.prepareExit()


def test_legacy_user_pause_is_not_an_auto_resume_consent(tmp_path):
    from mediadock.services.database import Database
    from mediadock.services.workspace_coordinator import DownloadCoordinator
    db = Database(tmp_path / 'legacy.db')
    db.upsert_task({'id': 'paused', 'url': 'https://example.test/user-paused', 'status': 'paused'})
    engines = StoppingEngines()
    owner = DownloadCoordinator(db, engines, auto_resume=True)
    owner.pump()
    assert owner.get_task('paused')['status'] == 'paused'
    assert not engines.started


def test_real_async_exit_confirms_intent_after_owner_cleanup(qapp, tmp_path, monkeypatch):
    from mediadock.core.recovery_intent import interruption
    first = make_backend(tmp_path, monkeypatch)
    bind_fake_engines(first)
    running = add_three(first, tmp_path)
    release = Event()
    original = first._file_engine.owner.close
    def delayed_close():
        assert release.wait(5)
        original()
    monkeypatch.setattr(first._file_engine.owner, 'close', delayed_close)
    try:
        assert first.requestExit() is False
        until(qapp, lambda: first._exit_async_phase == 'cleanup', timeout=3)
        for task in running:
            saved = first._database.get_task(task['id'])
            assert interruption(saved, confirmed=False)['stop_confirmed'] is True
        assert not first._exit_prepared
        release.set()
        until(qapp, lambda: first._exit_prepared, timeout=3)
        for task in running:
            assert interruption(first._database.get_task(task['id']), confirmed=True)
    finally:
        release.set()
        until(qapp, lambda: first._exit_prepared, timeout=3)
    second = make_backend(tmp_path, monkeypatch)
    restarted = bind_fake_engines(second)
    try:
        second.uiReady()
        assert restarted.active == {task['id'] for task in running}
        second.uiReady()
        assert len(restarted.started) == 3  # A second readiness signal cannot duplicate writers.
    finally:
        assert second.prepareExit()


def test_disabled_recovery_still_loads_history_without_admission(qapp, tmp_path, monkeypatch):
    first = make_backend(tmp_path, monkeypatch)
    bind_fake_engines(first)
    running = add_three(first, tmp_path)
    assert first.saveSettings({'restoreTasks': False})
    assert first.prepareExit()
    second = make_backend(tmp_path, monkeypatch)
    restarted = bind_fake_engines(second)
    try:
        assert not second._settings_model.general.restore_incomplete_tasks
        assert {task['id'] for task in second._queue.tasks} == {task['id'] for task in running}
        second.uiReady()
        assert not restarted.active
        assert all(task['status'] == 'paused' for task in second._queue.tasks)
    finally:
        assert second.prepareExit()


def test_uncertain_stop_cannot_confirm_until_same_owner_ack(tmp_path):
    from mediadock.core.recovery_intent import interruption
    from mediadock.services.database import Database
    from mediadock.services.workspace_coordinator import DownloadCoordinator
    from test_workspace_queues import tasks
    db = Database(tmp_path / 'uncertain.db')
    engines = Engines()
    owner = DownloadCoordinator(db, engines, restore=False)
    running = [owner.enqueue(task, start=True) for task in tasks(tmp_path)]
    owner.request_safe_stop(for_exit=True)
    token = owner.exit_token
    assert not owner.safe and len(owner.running_ids) == 3
    assert db.confirm_normal_exit(token) == 0
    owner.request_safe_stop(for_exit=True)
    assert owner.exit_token == token
    assert all(interruption(db.get_task(t['id']), confirmed=False) for t in running)
    engines.active.clear()  # Positively acknowledged stop by the original owners.
    for task in running:
        owner.process_stopped(task['id'], schedule=False)
    assert owner.safe
    assert db.confirm_normal_exit(uuid4().hex) == 0
    assert db.confirm_normal_exit(token) == 3
    restarted = StoppingEngines()
    restored = DownloadCoordinator(db, restarted, auto_resume=True)
    restored.pump()
    assert restarted.active == {task['id'] for task in running}


@pytest.mark.parametrize('mutation', [
    {'schema': True}, {'task_id': 'different-task'}, {'engine': 'unknown'},
    {'queue_kind': 'bt'}, {'token': 'bad'}, {'confirmed': 'true'},
    {'stop_confirmed': False}, {'prior_status': 'sharing'}, {'prior_status': []},
])
def test_invalid_exit_marker_is_not_consent(mutation):
    from mediadock.core.recovery_intent import EXIT_INTENT, mark_interruption, recoverable_exit
    task = {'id': 'v', 'url': 'https://example.test/owned', 'status': 'downloading', 'raw_options': {}}
    mark_interruption(task, uuid4().hex)
    task.update(status='paused', error_code=None)
    task['raw_options'][EXIT_INTENT].update(confirmed=True, stop_confirmed=True)
    assert recoverable_exit(task)
    altered = deepcopy(task)
    altered['raw_options'][EXIT_INTENT].update(mutation)
    assert not recoverable_exit(altered)


def test_profile_confirmation_still_blocks_recovered_task(tmp_path):
    from mediadock.services.database import Database
    from mediadock.services.workspace_coordinator import DownloadCoordinator
    class ProfileGate(StoppingEngines):
        def admission_reason(self, task):
            return '需要确认网络配置' if task['queue_kind'] == 'bt' else ''
    db = Database(tmp_path / 'profile.db')
    engines = StoppingEngines()
    owner = DownloadCoordinator(db, engines, restore=False)
    task = owner.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback'), start=True)
    owner.request_safe_stop(for_exit=True)
    assert owner.safe and db.confirm_normal_exit(owner.exit_token) == 1
    restarted = ProfileGate()
    restored = DownloadCoordinator(db, restarted, auto_resume=True)
    restored.pump()
    assert not restarted.active
    assert restored.get_task(task['id'])['wait_reason'] == '需要确认网络配置'


def test_recovery_preserves_bytes_and_clears_stale_rate(tmp_path):
    from mediadock.services.database import Database
    from mediadock.services.workspace_coordinator import DownloadCoordinator
    db = Database(tmp_path / 'bytes.db')
    engines = StoppingEngines()
    owner = DownloadCoordinator(db, engines, restore=False)
    task = owner.enqueue({'id': 'bytes', 'url': 'https://example.test/owned', 'proxy_mode': 'direct'}, start=True)
    owner.update_progress(task['id'], downloaded_bytes=12345, total_bytes=54321, progress=22.7, speed=1000, eta=20)
    owner.request_safe_stop(for_exit=True)
    assert db.confirm_normal_exit(owner.exit_token) == 1
    restored = DownloadCoordinator(db, StoppingEngines(), auto_resume=True)
    task = restored.get_task(task['id'])
    assert task['downloaded_bytes'] == 12345 and task['progress'] == 22.7
    assert task['speed'] is None and task['eta'] is None


@pytest.mark.parametrize('operation', ['pause', 'cancel'])
def test_explicit_user_action_supersedes_exit_intent(tmp_path, operation):
    from mediadock.core.recovery_intent import interruption
    from mediadock.services.database import Database
    from mediadock.services.workspace_coordinator import DownloadCoordinator
    db = Database(tmp_path / 'superseded.db')
    engines = StoppingEngines()
    owner = DownloadCoordinator(db, engines, restore=False)
    task = owner.enqueue({'id': 'superseded', 'url': 'https://example.test/owned', 'proxy_mode': 'direct'}, start=True)
    owner.request_safe_stop(for_exit=True)
    assert interruption(db.get_task(task['id']), confirmed=False)
    getattr(owner, operation)(task['id'])
    assert db.confirm_normal_exit(owner.exit_token) == 0
    assert not interruption(db.get_task(task['id']))
    restarted = StoppingEngines()
    restored = DownloadCoordinator(db, restarted, auto_resume=True)
    restored.pump()
    assert not restarted.active


def test_checkpoint_failure_does_not_grant_recovery_and_can_retry(qapp, tmp_path, monkeypatch):
    from mediadock.core.recovery_intent import interruption
    first = make_backend(tmp_path, monkeypatch)
    bind_fake_engines(first)
    running = add_three(first, tmp_path)
    original = first._database.confirm_normal_exit
    def failed_checkpoint(token, **kwargs):
        raise OSError('owned checkpoint failure')
    monkeypatch.setattr(first._database, 'confirm_normal_exit', failed_checkpoint)
    first.requestExit()
    until(qapp, lambda: bool(first._exit_cleanup_error), timeout=3)
    assert not first._exit_prepared
    for task in running:
        assert interruption(first._database.get_task(task['id']), confirmed=False)
    monkeypatch.setattr(first._database, 'confirm_normal_exit', original)
    first._exit_deadline = 0
    first._poll_exit()
    assert not first._exit_draining
    first.requestExit()
    until(qapp, lambda: first._exit_prepared, timeout=3)
    for task in running:
        assert interruption(first._database.get_task(task['id']), confirmed=True)
