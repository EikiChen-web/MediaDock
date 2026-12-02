"""RC4 auto-preview, saved global templates and task snapshot boundaries."""
from copy import deepcopy
import hashlib
from threading import Event

import pytest
from PySide6.QtCore import QObject
from PySide6.QtTest import QTest

from mediadock.app import dispose_qml_engine
from mediadock.core.bt_network import default_profile, new_profile
from mediadock.core.bt_preview_input import local_torrent
from mediadock.core.bt_trackers import edit, initial
from mediadock.core.bt_transfer import make_bt_task
from mediadock.models.enums import Theme
from mediadock.services.settings_service import SettingsService
from test_aria2_ui import backend, qapp
from test_aria2_http import until
from test_bt_core import metadata
from test_bt_imports import server
from test_bt_tracker_selection_qml import click, settle, tracker_view
from test_workspace_ui import scene


def encode(value):
    if isinstance(value, bytes):
        return str(len(value)).encode() + b':' + value
    if isinstance(value, int):
        return b'i' + str(value).encode() + b'e'
    if isinstance(value, list):
        return b'l' + b''.join(encode(item) for item in value) + b'e'
    return b'd' + b''.join(encode(key) + encode(value[key]) for key in sorted(value)) + b'e'


def torrent(tmp_path):
    path = tmp_path / 'owned.torrent'
    path.write_bytes(encode({b'info': {b'name': b'owned.bin', b'length': 3, b'piece length': 16384, b'pieces': hashlib.sha1(b'abc').digest()}}))
    return path


def capture_preview(backend, monkeypatch):
    engine, calls = backend.btController, []
    def read(source, mode, extra):
        assert not engine.busy
        engine.preview_generation += 1
        engine.preview_cancel = Event()
        engine.preview_active = True
        engine.preview = None
        calls.append((source, mode, deepcopy(extra), engine.preview_generation))
        engine.stateChanged.emit()
        return True
    monkeypatch.setattr(engine, '_read_source', read)
    return calls


def complete(backend, generation, name='owned'):
    value = metadata()
    value.update(name=name, private=False, profile=backend.btController.networkProfile)
    backend.btController._apply(generation, 'preview', {'value': value, 'error': '', 'cancelled': False})


def save_globals(backend, **changes):
    draft = {**backend.btImports.globalSettings, **changes}
    assert backend.saveSettings({'globalTrackers': draft})
    return backend.btImports.globalSettings


def test_local_picker_reads_automatically_and_cancel_or_invalid_does_not(backend, qapp, tmp_path, monkeypatch):
    path = torrent(tmp_path); calls = capture_preview(backend, monkeypatch)
    chosen = [str(path)]
    monkeypatch.setattr(backend.btController, 'chooseTorrent', lambda: chosen[0])
    engine, window, warnings = scene(backend)
    try:
        backend.setWorkspace('bt'); settle(qapp)
        click(window, window.findChild(QObject, 'btOpenTorrent'), qapp)
        assert len(calls) == 1 and calls[0][0] == str(path)
        assert window.findChild(QObject, 'btPreviewStatus').property('text') == '正在读取文件清单'
        assert not backend._queue.tasks
        complete(backend, calls[0][3]); settle(qapp)
        assert backend.btController.ready and window.findChild(QObject, 'btPreviewFiles').property('count') == 3
        assert window.findChild(QObject, 'btPreviewStatus').property('text') != '正在读取文件清单'
        QTest.qWait(700); settle(qapp)
        assert len(calls) == 1
        chosen[0] = ''
        click(window, window.findChild(QObject, 'btChooseTorrent'), qapp)
        assert backend.btController.ready and len(calls) == 1
        chosen[0] = str(tmp_path / 'bad.torrent'); (tmp_path / 'bad.torrent').write_bytes(b'not metainfo')
        click(window, window.findChild(QObject, 'btChooseTorrent'), qapp)
        QTest.qWait(700); settle(qapp)
        assert len(calls) == 1 and not backend.btController.ready
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


def test_magnet_debounce_submit_cancel_late_profile_and_navigation(backend, qapp, monkeypatch):
    service = backend.btImports; calls = capture_preview(backend, monkeypatch)
    first = 'magnet:?xt=urn:btih:' + 'a' * 40
    second = 'magnet:?xt=urn:btih:' + 'b' * 40
    service.previewInputChanged(first[:-1]); QTest.qWait(700)
    assert not calls
    service.previewInputChanged(first); until(qapp, lambda: len(calls) == 1)
    assert calls[0][2] == {'supplement': '', 'public_consent': False, 'disclosure_consent': False}
    for kind in ('bt', 'http', 'video', 'bt'):
        backend.setWorkspace(kind)
    service.previewInputChanged(first); QTest.qWait(700)
    assert len(calls) == 1
    service.previewInputChanged(second)
    assert backend.btController.preview_cancel.is_set()
    complete(backend, calls[0][3], 'stale'); assert not backend.btController.ready
    until(qapp, lambda: len(calls) == 2)
    service.cancelInputPreview(); complete(backend, calls[1][3], 'cancelled')
    assert not backend.btController.ready and not service.input_pending
    service.previewInputChanged(first)
    backend.btController._profile = new_profile('direct', consent=True)
    backend.btController.stateChanged.emit(); QTest.qWait(700)
    assert len(calls) == 2 and not service.input_pending
    assert service.submitPreviewInput(first, '', False, False)
    complete(backend, calls[-1][3]); QTest.qWait(700)
    assert len(calls) == 3 and backend.btController.ready
    assert not backend._queue.tasks


@pytest.mark.parametrize('change', ['remove', 'corrupt'])
def test_debounce_revalidation_failure_clears_visible_progress(backend, qapp, tmp_path, monkeypatch, change):
    path = torrent(tmp_path); calls = capture_preview(backend, monkeypatch)
    engine, window, warnings = scene(backend)
    try:
        backend.setWorkspace('bt'); settle(qapp)
        click(window, window.findChild(QObject, 'btAddTask'), qapp)
        window.findChild(QObject, 'btSource').setProperty('text', str(path)); settle(qapp)
        assert window.findChild(QObject, 'btPreviewBusy').property('running')
        if change == 'remove':
            path.unlink()
        else:
            path.write_bytes(b'not metainfo')
        until(qapp, lambda: bool(backend.btImports.inputError)); settle(qapp)
        assert not calls and not backend._queue.tasks and not backend.btImports.input_pending
        assert not window.findChild(QObject, 'btPreviewBusy').property('running')
        assert '输入已失效' in window.findChild(QObject, 'btPreviewStatus').property('text')
        backend.btImports.cancelInputPreview(); settle(qapp)
        assert not backend.btImports.inputError and not window.findChild(QObject, 'btPreviewBusy').property('running')
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


def test_url_uses_batch_fetch_once_and_directly_selects_tree(backend, qapp, monkeypatch):
    service = backend.btImports; calls = capture_preview(backend, monkeypatch)
    from mediadock.services.bt_import_fetch import FetchResult
    body = b'd4:infodee'
    fetches = []
    def fetched(source, *args, **kwargs):
        fetches.append(source)
        return FetchResult(body=body, digest=hashlib.sha256(body).hexdigest(), etag='', modified='')
    monkeypatch.setattr('mediadock.services.bt_import_service.fetch', fetched)
    service.previewInputChanged('http://127.0.0.1/owned.torrent')
    until(qapp, lambda: len(calls) == 1)
    complete(backend, calls[0][3]); settle(qapp)
    assert len(fetches) == 1 and backend.btController.ready
    assert backend.btController.preview['original_source'] == 'http://127.0.0.1/owned.torrent'
    for kind in ('http', 'bt', 'video', 'bt'):
        backend.setWorkspace(kind)
    QTest.qWait(700); settle(qapp)
    assert len(fetches) == len(calls) == 1 and not backend._queue.tasks


@pytest.mark.parametrize('theme', [Theme.LIGHT, Theme.DARK])
def test_two_switches_cancel_save_restart_and_single_header(backend, qapp, theme, monkeypatch):
    backend._settings_model.general.theme = theme
    fetches = []
    monkeypatch.setattr('mediadock.services.bt_import_service.fetch', lambda *args, **kwargs: fetches.append(args))
    engine, window, warnings = scene(backend)
    try:
        assert len(window.findChildren(QObject, 'httpProxyStatus')) == 1
        badge = window.findChild(QObject, 'httpProxyStatus')
        assert badge.property('text').startswith('视频默认：')
        assert badge.property('needsProxy') == (backend.settings['defaultRoute'] == 'proxy')
        backend.openSettings('bt'); settle(qapp)
        manual = window.findChild(QObject, 'globalManualTrackersEnabled'); urls = window.findChild(QObject, 'globalUrlTrackersEnabled')
        assert not manual.property('checked') and not urls.property('checked') and not fetches
        manual.setProperty('checked', True); urls.setProperty('checked', True)
        window.findChild(QObject, 'globalManualTrackers').setProperty('text', 'http://127.0.0.1/a\nhttp://127.0.0.1/a\ninvalid')
        window.findChild(QObject, 'trackerSourceUrl').setProperty('text', 'https://ngosang.github.io/trackerslist/trackers_all.txt')
        assert window.findChild(QObject, 'globalManualTrackerCounts').property('text') == '有效 1 · 重复 1 · 无效 1 · 当前模式不可用 0'
        window.findChild(QObject, 'cleanTrackerDraft').clicked.emit()
        assert window.findChild(QObject, 'globalManualTrackers').property('text') == 'http://127.0.0.1/a'
        assert not backend.btImports.globalSettings['manual_text']
        window.findChild(QObject, 'settingsDialog').close(); settle(qapp)
        assert not backend.btImports.globalSettings['manual_enabled'] and not backend.btImports.globalSettings['url_enabled']
        backend.openSettings('bt'); settle(qapp)
        assert not manual.property('checked') and not urls.property('checked')
        manual.setProperty('checked', True); urls.setProperty('checked', True)
        window.findChild(QObject, 'globalManualTrackers').setProperty('text', 'http://127.0.0.1/a')
        window.findChild(QObject, 'trackerSourceUrl').setProperty('text', 'https://ngosang.github.io/trackerslist/trackers_all.txt')
        click(window, window.findChild(QObject, 'settingsSave'), qapp)
        assert not window.findChild(QObject, 'settingsDialog').property('visible') and not fetches
        saved = SettingsService(backend._settings_service.path).get('bt_global_trackers')
        assert saved['manual_enabled'] and saved['url_enabled'] and saved['version'] == 1
        backend.openSettings('bt'); settle(qapp)
        assert manual.property('checked') and urls.property('checked')
        window.findChild(QObject, 'settingsDialog').close()
        assert not warnings, warnings
    finally:
        dispose_qml_engine(engine)


def test_rejected_save_cannot_partially_enable_globals(backend, monkeypatch):
    draft = {**backend.btImports.globalSettings, 'manual_enabled': True, 'manual_text': 'http://127.0.0.1/a'}
    assert not backend.saveSettings({'globalTrackers': draft, 'customArgs': '--exec unsafe'})
    assert not backend.btImports.globalSettings['manual_enabled']
    monkeypatch.setattr('mediadock.services.settings_service.os.replace', lambda *_: (_ for _ in ()).throw(OSError('fixture disk failure')))
    assert not backend.saveSettings({'globalTrackers': draft})
    assert not backend.btImports.globalSettings['manual_enabled']


def test_global_fetch_updates_cache_without_enable_and_failure_keeps_good(backend, qapp):
    service = backend.btImports
    with server() as (url, requests):
        assert service.fetchGlobalSource(url + '/304'); until(qapp, lambda: not service.source_cancel)
        assert len(service.sources_data) == 1 and service.globalSourceStatus(url + '/304')['cache_valid']
        original = deepcopy(service.sources_data[0])
        assert not service.globalSettings['url_enabled']
        assert service.fetchGlobalSource(url + '/304'); until(qapp, lambda: not service.source_cancel)
        assert requests[-1][1]['If-None-Match'] and service.sources_data[0]['digest'] == original['digest']
        original = deepcopy(service.sources_data[0])
        # Same source can fail without replacing its latest valid cache.
        from mediadock.services.bt_import_fetch import FetchResult
        from unittest.mock import patch
        with patch('mediadock.services.bt_import_service.fetch', return_value=FetchResult(body=b'<html>error</html>', digest='b'*64, etag='', modified='')):
            assert service.fetchGlobalSource(url + '/304'); until(qapp, lambda: not service.source_cancel)
        assert service.sources_data[0]['digest'] == original['digest'] and service.sources_data[0]['urls'] == original['urls']
        assert service.globalSourceStatus(url + '/304')['cache_valid']


@pytest.mark.parametrize('mode,udp,expected', [('direct', False, 1), ('direct', True, 2), ('socks5', False, 1), ('loopback', False, 0)])
def test_public_global_snapshot_preserves_original_and_filters(mode, udp, expected, backend, tmp_path):
    profile = default_profile() if mode == 'loopback' else new_profile(mode, consent=True, udp_tracker=udp, proxy_host='127.0.0.1' if mode == 'socks5' else '', proxy_port=7897 if mode == 'socks5' else 0)
    save_globals(backend, manual_enabled=True, manual_text='https://tracker.example.org/a?passkey=Exact%2F\nudp://tracker.example.org:80/a')
    meta = metadata(); meta.update(private=False, profile=profile, trackers=[{'url': 'http://127.0.0.1/original?passkey=Raw%2F', 'tier': 4}])
    before = deepcopy(meta); result = backend.btImports.apply_templates(meta)
    assert meta == before and result['hashes'] == before['hashes'] and result['metadata_key'] == before['metadata_key']
    config = result['tracker_config']; assert config['original'][0]['url'] == before['trackers'][0]['url']
    assert config['original'][0]['tier'] == 4 and config['effective'][0] == config['original'][0]
    assert len(config['effective']) == expected + 1
    assert all(row['tier'] == 5 for row in config['effective'][1:])
    task = make_bt_task(result, str(tmp_path), [4, 0], mode)
    snapshot = deepcopy(task['raw_options']['bt'])
    save_globals(backend, manual_enabled=False)
    assert task['raw_options']['bt'] == snapshot and snapshot['global_trackers_snapshot']['version'] == 1
    edited = edit(snapshot, 'delete', identity=config['effective'][-1]['id'])
    assert edited['effective'] != config['effective']
    assert len(edited['effective']) == len(config['effective']) - 1


@pytest.mark.parametrize('private', [True, None])
def test_private_and_unknown_never_receive_global_lists(backend, private):
    save_globals(backend, manual_enabled=True, manual_text='http://127.0.0.1/extra')
    meta = {'private': private, 'profile': default_profile(), 'trackers': [{'url': 'http://127.0.0.1/authorized', 'tier': 7}]}
    assert backend.btImports.apply_templates(meta) == meta
    assert not backend.btController.readMagnet('magnet:?xt=urn:btih:' + 'a'*40, 'loopback', 'http://127.0.0.1/extra', False, False)


def test_missing_url_cache_does_not_block_original_and_is_explicit(backend):
    save_globals(backend, url_enabled=True, source_url='https://ngosang.github.io/trackerslist/trackers_all.txt')
    meta = {'private': False, 'profile': default_profile(), 'trackers': ['http://127.0.0.1/original']}
    result = backend.btImports.apply_templates(meta)
    assert result['tracker_config']['effective'] == result['tracker_config']['original']
    assert result['global_trackers_snapshot']['url_status'] == 'NO_VALID_CACHE'
    assert '本次未附加 URL 来源' in backend.btImports.message


@pytest.mark.parametrize('cache_state', ['pending', 'failed'])
def test_new_empty_source_is_rejected_through_actual_task_editor(backend, qapp, tracker_view, monkeypatch, cache_state):
    from mediadock.services import bt_import_fetch
    release = Event()
    def fetch(*args, **kwargs):
        if cache_state == 'pending':
            assert release.wait(5), 'Owned test fetch was not released'
        return bt_import_fetch.fetch(*args, **kwargs)
    monkeypatch.setattr('mediadock.services.bt_import_service.fetch', fetch)
    window, dialog, task, warnings = tracker_view
    before = deepcopy(task['raw_options']['bt'])
    with server() as (url, _):
        try:
            assert backend.btImports.fetchGlobalSource(url + '/html')
            if cache_state == 'failed':
                until(qapp, lambda: not backend.btImports.source_cancel)
            source = backend.btImports.sources_data[0]
            assert not source['urls'] and not backend.btImports.sources[0]['cache_valid']
            click(window, window.findChild(QObject, 'taskSourceEntry'), qapp)
            window.findChild(QObject, 'taskSourceConsent').setProperty('checked', True); settle(qapp)
            click(window, window.findChild(QObject, 'taskApplySource'), qapp)
            status = window.findChild(QObject, 'taskSourceStatus')
            assert status.property('visible') and '无有效缓存' in status.property('text')
            assert window.findChild(QObject, 'taskTrackerSourceDialog').property('visible')
            assert task['raw_options']['bt'] == before and backend._bt_engine.owner.process is None
            assert not warnings, warnings
        finally:
            release.set()
            until(qapp, lambda: not backend.btImports.source_cancel)


@pytest.mark.parametrize('mode', ['socks5', 'direct'])
def test_explicit_udp_only_magnet_can_use_confirmed_https_supplement(backend, qapp, monkeypatch, mode):
    engine = backend.btController; service = backend.btImports
    engine._profile = new_profile(mode, consent=True, proxy_host='127.0.0.1' if mode == 'socks5' else '', proxy_port=1080 if mode == 'socks5' else 0)
    engine.stateChanged.emit()
    calls = capture_preview(backend, monkeypatch)
    source = 'magnet:?xt=urn:btih:' + 'a'*40 + '&tr=udp%3A%2F%2Ftracker.example.org%3A80%2Fannounce'
    supplement = 'https://tracker.example.org/announce?passkey=Exact%2F'
    service.previewInputChanged(source); QTest.qWait(700)
    assert not calls
    for public, disclose in [(False, False), (True, False), (False, True)]:
        assert not service.submitPreviewInput(source, supplement, public, disclose)
    assert not calls
    assert service.submitPreviewInput(source, supplement, True, True)
    assert calls[0][2] == {'supplement': supplement, 'public_consent': True, 'disclosure_consent': True}
    assert not backend._queue.tasks


@pytest.mark.parametrize('notice', ['no_cache', 'limit'])
def test_local_creation_feedback_is_visible_and_bound_to_created_snapshot(backend, qapp, tmp_path, monkeypatch, notice):
    if notice == 'no_cache':
        save_globals(backend, url_enabled=True, source_url='https://ngosang.github.io/trackerslist/trackers_all.txt')
    else:
        save_globals(backend, manual_enabled=True, manual_text='\n'.join('http://127.0.0.1/extra%d' % i for i in range(10)))
    calls = capture_preview(backend, monkeypatch)
    engine, window, warnings = scene(backend)
    try:
        backend.setWorkspace('bt'); settle(qapp)
        click(window, window.findChild(QObject, 'btAddTask'), qapp)
        window.findChild(QObject, 'btSource').setProperty('text', str(torrent(tmp_path)))
        until(qapp, lambda: len(calls) == 1)
        value = metadata(); value.update(private=False, profile=default_profile())
        if notice == 'limit':
            value['trackers'] = [{'url': 'http://127.0.0.1/original%d' % i, 'tier': i % 3} for i in range(195)]
        backend.btController._apply(calls[0][3], 'preview', {'value': value, 'error': '', 'cancelled': False})
        click(window, window.findChild(QObject, 'btEnqueue'), qapp)
        until(qapp, lambda: bool(backend._queue.tasks)); settle(qapp)
        assert not window.findChild(QObject, 'btImportWindow').isVisible()
        visible = window.findChild(QObject, 'taskToastText')
        expected = '本次未附加 URL 来源' if notice == 'no_cache' else '已跳过 5 项'
        assert visible.property('visible') and expected in visible.property('text')
        backend.btImports._message = '上次其他来源的结果'; backend.btImports.stateChanged.emit(); settle(qapp)
        assert expected in visible.property('text') and '上次' not in visible.property('text')
        assert not backend.btController.attempts and not warnings, warnings
    finally:
        dispose_qml_engine(engine)


def test_url_snapshot_dedup_and_task_deletion_persist_without_resurrection(backend, qapp, tmp_path):
    from mediadock.services.database import Database
    service = backend.btImports
    with server() as (url, _):
        assert service.fetchGlobalSource(url + '/304'); until(qapp, lambda: not service.source_cancel)
        cached = deepcopy(service.sources_data[0])
        save_globals(backend, manual_enabled=True, manual_text=cached['urls'][0] + '\nhttp://127.0.0.1/manual', url_enabled=True, source_url=url + '/304')
        meta = metadata(); meta.update(private=False, profile=default_profile(), trackers=[{'url': 'http://127.0.0.1/original?passkey=A%2FB', 'tier': 7}])
        result = service.apply_templates(meta)
        config = result['tracker_config']
        assert [row['url'] for row in config['effective']] == [meta['trackers'][0]['url'], cached['urls'][0], 'http://127.0.0.1/manual']
        assert result['global_trackers_snapshot']['sources'][1]['cache_digest'] == cached['digest']
        assert result['global_trackers_snapshot']['sources'][1]['source_id'] == cached['id']
        task = backend._queue.enqueue(make_bt_task(result, str(tmp_path), [4, 0], 'loopback'))
        bt = deepcopy(task['raw_options']['bt']); removed = bt['trackers']['effective'][1]['id']
        bt['trackers'] = edit(bt, 'delete', identity=removed)
        backend._queue.update_bt(task['id'], bt)
        expected = deepcopy(backend._queue.get_task(task['id'])['raw_options']['bt'])
        assert service.fetchGlobalSource(url + '/304'); until(qapp, lambda: not service.source_cancel)
        save_globals(backend, manual_enabled=False, url_enabled=False)
        assert backend._queue.get_task(task['id'])['raw_options']['bt'] == expected
        database = Database(backend._database.path)
        try:
            restored = database.get_task(task['id'])['raw_options']['bt']
            assert restored == expected and all(row['id'] != removed for row in restored['trackers']['effective'])
        finally:
            database.close()


def test_failed_creation_retry_snapshots_latest_globals(backend, qapp, tmp_path):
    save_globals(backend, manual_enabled=True, manual_text='http://127.0.0.1/global')
    controller = backend.btController
    value = metadata(); value.update(private=False, profile=default_profile(), trackers=['http://127.0.0.1/original'])
    controller.preview = deepcopy(value); controller.files.reset(value['files'])
    assert controller.enqueue(str(tmp_path / 'missing-parent'), False, 0, 0)
    until(qapp, lambda: not controller.creating)
    assert controller.preview == value and not backend._queue.tasks
    save_globals(backend, manual_enabled=False)
    assert controller.enqueue(str(tmp_path), False, 0, 0)
    until(qapp, lambda: bool(backend._queue.tasks))
    config = backend._queue.tasks[0]['raw_options']['bt']['trackers']
    assert config['effective'] == config['original']


def test_global_url_refresh_uses_24_hour_throttle(backend, qapp, monkeypatch):
    clock = [200000.0]
    monkeypatch.setattr('mediadock.services.bt_import_service.time.time', lambda: clock[0])
    service = backend.btImports
    with server() as (url, requests):
        assert service.fetchGlobalSource(url + '/304'); until(qapp, lambda: not service.source_cancel)
        save_globals(backend, url_enabled=True, source_url=url + '/304')
        clock[0] += 86399; service._auto_refresh()
        assert len(requests) == 1 and not service.source_cancel
        clock[0] += 1; service._auto_refresh(); until(qapp, lambda: not service.source_cancel)
        assert len(requests) == 2 and requests[-1][1]['If-None-Match']


def test_global_limit_preserves_original_and_reports_skipped(backend):
    save_globals(backend, manual_enabled=True, manual_text='\n'.join('http://127.0.0.1/extra%d' % i for i in range(10)))
    meta = {'private': False, 'profile': default_profile(), 'trackers': [{'url': 'http://127.0.0.1/original%d' % i, 'tier': i % 3} for i in range(195)]}
    result = backend.btImports.apply_templates(meta)
    assert len(result['tracker_config']['effective']) == 200 and len(result['tracker_config']['original']) == 195
    assert result['global_trackers_snapshot']['skipped_limit'] == 5


@pytest.mark.parametrize('body', [b'', b'garbage', b'd4:infodee', b'd4:infod4:name1:xeetrailing', b'd1:ai01ee', b'd1:ai1e1:ai2ee'])
def test_invalid_local_file_never_qualifies_for_auto_read(tmp_path, body):
    path = tmp_path / 'invalid.torrent'; path.write_bytes(body)
    assert not local_torrent(str(path))
