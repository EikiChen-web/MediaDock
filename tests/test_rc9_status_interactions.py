"""Recovery projection, preserved routing, actual menu events and bounded metrics."""
from copy import deepcopy
import json
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtTest import QSignalSpy, QTest

from mediadock.app import dispose_qml_engine
from mediadock.core.bt_trackers import status_rows
from mediadock.core.bt_transfer import make_bt_task
from mediadock.models.enums import ProxyMode
from mediadock.services.bt_engine import BtAttempt
from mediadock.services.gui_metrics import GuiMetrics
from mediadock.services.settings_service import SettingsService
from mediadock.ui.task_model import TaskListModel, format_bytes
from test_aria2_ui import backend, qapp
from test_bt_core import metadata
from test_bt_trackers import task as tracker_task
from test_bt_tracker_selection_qml import click, settle, tracker_view, visual_find
from test_workspace_ui import scene


def test_new_user_direct_preserves_saved_proxy_and_legacy_routes(tmp_path):
    path = tmp_path / 'settings.json'
    assert SettingsService(path).load_model().network.default_route is ProxyMode.DIRECT
    for network in ({'proxy_url': 'http://127.0.0.1:24680'},
                    {'youtube_proxy': 'http://127.0.0.1:24680'},
                    {'default_route': 'proxy', 'proxy_url': 'http://127.0.0.1:24680'}):
        path.write_text(json.dumps({'network': network}), encoding='utf-8')
        service = SettingsService(path)
        assert service.load_model().network.default_route is ProxyMode.PROXY
        service.save_model(service.load_model())
        assert SettingsService(path).load_model().network.default_route is ProxyMode.PROXY
    path.write_text(json.dumps({'network': {'default_route': 'direct', 'proxy_url': 'http://127.0.0.1:24680'}}), encoding='utf-8')
    assert SettingsService(path).load_model().network.default_route is ProxyMode.DIRECT


@pytest.mark.parametrize('workspace,route,warning', [('bt', 'proxy', False), ('http', 'direct', False), ('video', 'direct', False), ('http', 'proxy', True)])
def test_proxy_poll_warning_only_for_effective_proxy_route(backend, monkeypatch, workspace, route, warning):
    backend.setWorkspace(workspace)
    backend._settings_model.network.default_route = ProxyMode(route)
    backend._status_message = 'sentinel'
    backend._proxy_available = True
    monkeypatch.setattr(backend, '_proxy_available_now', lambda: False)
    backend._poll_proxy()
    assert ('代理不可用' in backend.statusMessage) is warning
    if not warning:
        assert backend.statusMessage == 'sentinel'


def test_recovery_retains_durable_bytes_until_native_check_then_uses_live_eta(backend, tmp_path):
    queue = backend._queue.queue_for('bt'); queue.process_manager = None
    task = queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback'), start=False)
    queue._tasks[task['id']]['status'] = 'checking'
    queue.update_progress(task['id'], downloaded_bytes=50, total_bytes=100, progress=50, speed=100, eta=9)
    attempt = BtAttempt(task['id'], 1, queue.get_task(task['id'])['raw_options']['bt'])
    engine = backend.btController; engine.attempts[task['id']] = attempt
    engine._profile['generation'] = 1
    event = {'phase': 'checking', 'upload_rate': 10, 'uploaded': 5, 'peers': 0, 'connected_seeds': 0,
             'full_seed': False, 'file_progress': [0, 0], 'file_transferred': [0, 0],
             'resume_state': 'present', 'tracker_error': 0, 'downloaded': 0, 'total': 100,
             'download_rate': 100, 'file_verified': False}
    try:
        engine._apply(attempt, 'progress', event)
        saved = queue.get_task(task['id'])
        assert (saved['downloaded_bytes'], saved['progress'], saved['speed'], saved['eta']) == (50, 50, None, None)
        model = TaskListModel([saved]); index = model.index(0)
        assert model.data(index, model.StatusTextRole) == '正在恢复'
        assert model.data(index, model.SpeedRole) == model.data(index, model.EtaRole) == ''
        assert backend._database.get_task(task['id'])['downloaded_bytes'] == 50
        engine._apply(attempt, 'progress', {**event, 'phase': 'downloading', 'file_verified': True,
                      'downloaded': 60, 'file_progress': [60, 0], 'download_rate': 10})
        current = queue.get_task(task['id'])
        assert (current['downloaded_bytes'], current['eta'], current['speed']) == (60, 4, 10)
        assert not current['raw_options']['bt']['restoring']
        queue.fail(task['id'], code='owned', message='owned', schedule=False)
        queue.retry(task['id'], start=False)
        assert queue.get_task(task['id'])['downloaded_bytes'] == 60
        assert queue.get_task(task['id'])['progress'] == 60
    finally:
        engine.attempts.pop(task['id'], None)


def test_waiting_peer_reason_and_connected_counts_do_not_infer_swarm_health(qapp, tmp_path):
    task = make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback')
    task['status'] = 'downloading'; task['raw_options']['bt'].update(phase='waiting_peers', connected_peers=0, connected_seeds=0)
    model = TaskListModel([task]); index = model.index(0)
    assert '不能据此判断无人分享' in model.data(index, model.RecoveryTextRole)
    task['raw_options']['bt'].update(connected_peers=7, connected_seeds=2, peer_sources={'dht': 99})
    model.apply_event('bt_state', task)
    assert '已连接 7（做种方 2）' in model.data(index, model.TypeSummaryRole)
    assert '99' not in model.data(index, model.TypeSummaryRole)
    task.update(status='completed', speed=12, eta=0)
    model.apply_event('completed', task)
    assert model.data(index, model.SpeedRole) == model.data(index, model.EtaRole) == ''
    assert format_bytes(1024) == '1.0 KiB' and format_bytes(1024 ** 3) == '1.0 GiB'


def test_tracker_error_category_is_value_free_and_not_guessed():
    bt = tracker_task(); original = bt['trackers']['effective'][0]
    native = [{'url': original['url'], 'last_error': {'value': 2, 'category': 'system'}, 'min_announce': 123}]
    row = status_rows(bt['trackers'], native, bt['profile'])[0]
    assert (row['error_code'], row['error_category'], row['next_allowed']) == (2, 'system', 123)
    native[0]['last_error']['category'] = 'https://unknown.test/?token=synthetic'
    assert status_rows(bt['trackers'], native, bt['profile'])[0]['error_category'] == ''


def test_tracker_due_and_future_labels_selection_hint_and_hidden_timer(tracker_view, backend, qapp):
    window, dialog, task, warnings = tracker_view
    panel = window.findChild(QObject, 'btTrackersPanel')
    rows = deepcopy(backend.taskTrackers['rows']); rows[0]['next_allowed'] = 1
    rows[0].update(error_code=2, error_category='system')
    rows[1]['next_allowed'] = 4102444800
    backend.taskTrackerModel.update(rows); settle(qapp)
    first = visual_find(window.contentItem(), 'trackerRowText_' + rows[0]['id'])
    second = visual_find(window.contentItem(), 'trackerRowText_' + rows[1]['id'])
    assert '现在可以通告' in first.property('text') and 'system:2' in first.property('text')
    assert '超时' not in first.property('text') and '等待' in second.property('text')
    hint = window.findChild(QObject, 'trackerSelectionHint')
    assert hint.property('visible') and '先选择一行' in hint.property('text')
    click(window, first, qapp); assert not hint.property('visible')
    dialog.close(); settle(qapp)
    before = panel.property('nowSeconds'); QTest.qWait(1100)
    assert panel.property('nowSeconds') == before and not warnings


@pytest.mark.parametrize('opening', ['button', 'keyboard', 'right'])
def test_same_more_menu_identity_and_delete_confirmation(backend, qapp, tmp_path, opening):
    backend._lifecycle_gate = True
    task = backend._queue.enqueue({'id': 'menu-stable', 'url': 'https://example.test/owned', 'title': 'Owned menu'}, start=False)
    engine, window, warnings = scene(backend)
    try:
        settle(qapp); row = visual_find(window.contentItem(), 'taskDelegate')
        row.forceActiveFocus()
        if opening == 'button':
            click(window, row.findChild(QObject, 'taskMoreButton'), qapp)
        elif opening == 'keyboard':
            QTest.keyClick(window, Qt.Key_F10, Qt.ShiftModifier); settle(qapp)
        else:
            point = row.mapToScene(QPointF(10, row.height() / 2))
            QTest.mouseClick(window, Qt.RightButton, Qt.NoModifier, point.toPoint()); settle(qapp)
        menu = row.findChild(QObject, 'taskMoreMenu')
        assert menu.property('visible') and menu.property('boundTaskId') == task['id']
        click(window, visual_find(window.contentItem(), 'taskRemoveMenuItem'), qapp)
        confirm = row.findChild(QObject, 'taskRemoveConfirmation')
        assert confirm.property('visible') and backend._queue.get_task(task['id'])
        QTest.keyClick(window, Qt.Key_Escape); settle(qapp)
        assert not confirm.property('visible') and backend._queue.get_task(task['id'])
        assert not warnings
    finally:
        dispose_qml_engine(engine)


def test_metrics_incremental_counts_are_bounded_value_free_and_output_after_finish(backend, qapp, tmp_path, monkeypatch):
    engine, window, warnings = scene(backend)
    metrics = GuiMetrics(backend, window, qapp)
    try:
        backend._queue.enqueue({'id': 'metrics-owned', 'url': 'https://example.test/?token=private-value', 'title': 'PRIVATE_TITLE'}, start=False)
        backend._queue.update_progress('metrics-owned', progress=10)
        metrics.timer.stop()
        # An early stall must survive eviction from the rolling quantile window.
        metrics.previous -= 1
        for _ in range(8500):
            metrics.tick()
        assert len(metrics.lateness) == 8192 and len(metrics.layouts) <= 128
        assert not list(Path(backend._data_dir).glob('diagnostics/gui-metrics-*.json'))
        metrics.finish(); metrics.save()
        raw = next(Path(backend._data_dir).glob('diagnostics/gui-metrics-*.json')).read_text()
        receipt = json.loads(raw)
        assert 'private-value' not in raw and 'PRIVATE_TITLE' not in raw and 'metrics-owned' not in raw
        assert receipt['models']['video']['resets'] == 0 and receipt['models']['video']['rows_inserted'] == 1
        assert receipt['models']['video']['data_changes'] >= 1 and not receipt['observation_errors']
        assert receipt['layouts'] and not warnings
        timing = receipt['event_lateness_ms']
        assert timing['max'] > 500 and timing['late_ticks']['over_500_ms'] >= 1
        assert timing['max_scope'] == 'all_event_ticks'
        assert timing['quantile_scope'] == 'retained_rolling_window'
        assert (timing['retained_samples'], timing['dropped_samples'], timing['first_retained_tick']) == (8192, 308, 309)
        assert timing['truncated'] and timing['p99'] == 0
        monkeypatch.setattr(metrics, 'geometry', lambda: (_ for _ in ()).throw(RuntimeError('PRIVATE_TITLE')))
        metrics.finish()
        assert metrics.receipt['observation_errors'] == ['RuntimeError']
    finally:
        metrics.timer.stop(); metrics.deleteLater(); dispose_qml_engine(engine)
