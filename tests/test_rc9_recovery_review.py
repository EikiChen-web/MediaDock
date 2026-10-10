"""Directed regressions for the first independent C1 review's failure paths."""
from copy import deepcopy
from threading import Event
from uuid import uuid4

import pytest

from mediadock.core.file_transfer import make_file_task
from mediadock.core.recovery_intent import EXIT_INTENT, STARTUP_HOLD, interruption
from mediadock.services.database import Database
from mediadock.services.workspace_coordinator import DownloadCoordinator
from test_aria2_http import until
from test_rc9_recovery import StoppingEngines, add_three, bind_fake_engines
from test_ui_backend import make_backend, qapp


def test_network_hold(tmp_path):
    db = Database(tmp_path / 'network.db')
    db.upsert_task({'id': 'legacy-waiting', 'url': 'https://example.test/owned',
                    'proxy_mode': 'proxy', 'status': 'waiting_network'})
    engines = StoppingEngines()
    owner = DownloadCoordinator(db, engines, auto_resume=True)
    assert owner.get_task('legacy-waiting')['raw_options'][STARTUP_HOLD]
    owner.set_proxy_available(True)
    assert not engines.started, 'Startup network probing is not permission to start a historical waiting task'
    assert owner.get_task('legacy-waiting')['raw_options'][STARTUP_HOLD]
    owner.start('legacy-waiting')
    assert engines.started


def test_http_internal_pause(qapp, tmp_path):
    from mediadock.services.aria2_engine import Aria2Engine, Attempt
    from mediadock.services.task_queue import TaskQueue
    engine = Aria2Engine('', tmp_path / 'owner')
    class Router(StoppingEngines):
        def is_running(self, task_id):
            return engine.is_running(task_id)
        def stop_task(self, task_id):
            engine.stop_task(task_id)
            self.active.discard(task_id)
    db = Database(tmp_path / 'http.db')
    router = Router()
    queue = TaskQueue(db, router, restore=False)
    engine.set_queue(queue)
    task = queue.enqueue(make_file_task('https://example.test/owned', str(tmp_path), 'owned.bin'), start=True)
    transfer = deepcopy(task['raw_options']['file_transfer'])
    attempt = Attempt(task['id'], 1, engine.owner.session, transfer, 2)
    engine.attempts[task['id']] = attempt
    token = uuid4().hex
    try:
        queue.set_scheduling_blocked(True)
        queue.pause(task['id'], exit_token=token, schedule=False)
        queue.hold_file_stop(task['id'])
        assert task['id'] in queue.running_ids
        engine._apply((attempt, attempt.epoch), 'stopped', {})
        saved = db.get_task(task['id'])
        assert interruption(saved, confirmed=False), 'Internal late-ACK cleanup is not explicit user pause'
        assert saved['raw_options'][EXIT_INTENT]['stop_confirmed'] is True
        assert task['id'] not in queue.running_ids
        assert db.confirm_normal_exit(token) == 1
    finally:
        engine.close()


def test_ack_persistence(tmp_path, monkeypatch):
    db = Database(tmp_path / 'ack.db')
    engines = StoppingEngines()
    owner = DownloadCoordinator(db, engines, restore=False)
    task = owner.enqueue({'id': 'ack', 'url': 'https://example.test/owned', 'proxy_mode': 'direct'}, start=True)
    original = db.upsert_task
    failures = []
    def fail_one_ack(row):
        marker = row['raw_options'].get(EXIT_INTENT, {})
        if marker.get('stop_confirmed') and not failures:
            failures.append(True)
            raise OSError('owned ACK persistence failure')
        return original(row)
    monkeypatch.setattr(db, 'upsert_task', fail_one_ack)
    owner.request_safe_stop(for_exit=True)
    assert failures and not engines.active
    assert not owner.safe, 'Unpersisted recovery ACK must retain the slot and prevent normal exit'
    assert task['id'] in owner.running_ids
    assert db.confirm_normal_exit(owner.exit_token) == 0
    owner.request_safe_stop(for_exit=True)
    assert owner.safe
    assert db.confirm_normal_exit(owner.exit_token) == 1


def test_owner_retry_batch(qapp, tmp_path, monkeypatch):
    first = make_backend(tmp_path, monkeypatch)
    bind_fake_engines(first)
    running = add_three(first, tmp_path)
    release_http, release_bt, new_bt_entered = Event(), Event(), Event()
    bt_close, http_close = first._bt_engine.owner.close, first._file_engine.owner.close
    calls = []
    def retry_bt():
        calls.append(True)
        if len(calls) == 1:
            raise OSError('owned first cleanup failure')
        new_bt_entered.set()
        assert release_bt.wait(8)
        bt_close()
    def blocked_http():
        assert release_http.wait(8)
        http_close()
    monkeypatch.setattr(first._bt_engine.owner, 'close', retry_bt)
    monkeypatch.setattr(first._file_engine.owner, 'close', blocked_http)
    ready = []
    first.exitReady.connect(lambda: ready.append(True))
    try:
        first.requestExit()
        until(qapp, lambda: first._exit_async_phase == 'cleanup' and first._bt_engine._close_error, timeout=3)
        old_checkpoint = first._exit_checkpoint_thread
        first._exit_deadline = 0
        first._poll_exit()
        first.requestExit()
        until(qapp, new_bt_entered.is_set, timeout=3)
        assert old_checkpoint.is_alive()
        release_http.set()
        until(qapp, lambda: not old_checkpoint.is_alive(), timeout=3)
        # Let the owner-thread poll see that old batch's completion.
        first._poll_exit()
        assert not ready
        assert all(interruption(first._database.get_task(task['id']), confirmed=False) for task in running), \
            'Old failed cleanup cannot confirm while its replacement is still running'
        release_bt.set()
        until(qapp, lambda: first._exit_prepared, timeout=3)
        assert ready
    finally:
        release_http.set(); release_bt.set()
        if not first._exit_prepared:
            first._exit_deadline = 0
            first._poll_exit()
            first.requestExit()
            until(qapp, lambda: first._exit_prepared, timeout=5)


def test_checkpoint_expected_set(tmp_path):
    from mediadock.core.queue_policy import RECOMMENDED
    db = Database(tmp_path / 'expected.db')
    engines = StoppingEngines()
    owner = DownloadCoordinator(db, engines, restore=False, policy={**RECOMMENDED, 'video': 2})
    for identity in ('one', 'two'):
        owner.enqueue({'id': identity, 'url': 'https://example.test/owned', 'proxy_mode': 'direct'}, start=True)
    assert engines.active == {'one', 'two'}
    owner.request_safe_stop(for_exit=True)
    expected = owner.normal_exit_ids()
    assert expected == {'one', 'two'}
    with pytest.raises(RuntimeError, match='task set'):
        db.confirm_normal_exit(owner.exit_token, expected_ids=expected | {'missing'})
    assert all(interruption(db.get_task(i), confirmed=False) for i in expected)
    assert db.confirm_normal_exit(owner.exit_token, expected_ids=expected) == 2
    assert db.confirm_normal_exit(owner.exit_token, expected_ids=expected) == 0
