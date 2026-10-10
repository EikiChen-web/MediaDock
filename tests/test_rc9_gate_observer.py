"""Synthetic observer qualification, never actual GUI/product acceptance."""
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import time

from mediadock.core.recovery_intent import EXIT_INTENT


def test_complete_observer_flow_preserves_all_capture_receipts(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[1] / 'scripts/rc9_recovery_gate.py'
    spec = importlib.util.spec_from_file_location('rc9_observer_test', path)
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    monkeypatch.setattr(gate, 'time', SimpleNamespace(monotonic=time.monotonic, sleep=lambda _: None))
    bt_ids = ['bt-running', 'bt-manual', 'bt-never-a', 'bt-never-b']
    running = {bt_ids[0], 'http-running', 'video-running'}
    rows = {}
    for identity in [*bt_ids, 'http-running', 'video-running']:
        rows[identity] = {'id': identity, 'engine': 'libtorrent_bt' if identity in bt_ids else identity.split('-')[0],
            'status': 'paused', 'downloaded_bytes': 0, 'options': {'bt': {'attempt': 0, 'phase': 'paused',
            'resume_generation': 0, 'root': str(tmp_path / 'bt')}}}
    settings = tmp_path / 'settings.json'
    settings.write_text(json.dumps({'restore_unfinished_tasks': True}), encoding='utf-8')
    digest = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
    (tmp_path / 'bt').mkdir()
    (tmp_path / 'bt/owned.bin').write_bytes(b'owned BT observer bytes')
    torrent = tmp_path / 'original.torrent'
    torrent.write_bytes(b'owned observer fixture, not metainfo')
    for identity in ('http-running', 'video-running'):
        target = tmp_path / (identity + '.bin')
        target.write_bytes(identity.encode())
        rows[identity]['final_filepath'] = str(target)
    demo = {'ordinary_sha256': digest(rows['http-running']['final_filepath']),
        'media_sha256': digest(rows['video-running']['final_filepath']),
        'seasons': [{'path': str(torrent), 'metainfo_sha256': digest(torrent),
                     'sha256': {'owned.bin': digest(tmp_path / 'bt/owned.bin')}}]}

    class Connection:
        def execute(self, _):
            for identity in running:
                if rows[identity]['status'] == 'downloading':
                    rows[identity]['downloaded_bytes'] += 65536
            return [{**{k: v for k, v in row.items() if k != 'options'},
                'raw_options_json': json.dumps(row['options'])} for row in deepcopy(rows).values()]
        def close(self):
            pass
    monkeypatch.setattr(gate, 'sqlite3', SimpleNamespace(connect=lambda *a, **k: Connection(), Row=gate.sqlite3.Row))
    desired, launches, captures, closes = True, [], [], []

    def action(request, **kwargs):
        nonlocal desired
        suffix = request.get('id_suffix')
        if suffix == 'settingsRestoreTasks':
            desired = request['checked']
        elif suffix == 'settingsSave':
            settings.write_text(json.dumps({'restore_unfinished_tasks': desired}), encoding='utf-8')
        elif suffix == 'taskPrimaryAction':
            row = rows[request['task_id']]
            if row['status'] == 'downloading':
                row['status'] = 'paused'
                row['options']['bt'].update(phase='paused', resume_generation=1)
            else:
                row['status'] = 'downloading'
                row['downloaded_bytes'] = 65536
                row['options']['bt']['attempt'] += 1
        elif suffix == 'settingsbtDownloadLimit':
            for identity in running:
                rows[identity]['status'] = 'completed'

    def capture(label, **kwargs):
        # Same exclusive creation used by the real owned-window driver.
        with (tmp_path / (label + '.request.json')).open('x') as stream:
            stream.write('{}')
        captures.append(label)

    def close_gui():
        closes.append(True)
        for identity in running:
            row = rows[identity]
            if row['status'] == 'downloading':
                row['status'] = 'paused'
                row['options'][EXIT_INTENT] = {'task_id': identity, 'confirmed': True, 'stop_confirmed': True}

    def launch():
        launches.append(True)
        if len(launches) == 1:
            for identity in running:
                row = rows[identity]
                row['status'] = 'downloading'
                row['options'].pop(EXIT_INTENT)
            rows[bt_ids[0]]['options']['bt']['attempt'] += 1

    def until(predicate, *args):
        assert predicate(), 'Observer contract did not converge in synthetic control'
    checks, result = [], {}
    gate.run_gate(data=tmp_path, work=tmp_path, demo=demo, bt_ids=bt_ids,
        http_id='http-running', video_id='video-running', args=SimpleNamespace(seconds=-1),
        action=action, capture=capture, close_gui=close_gui, launch=launch, until=until,
        tasks=lambda: [], digest=digest, checks=checks, result=result)
    assert len(captures) == len(set(captures)) == 6
    assert [item['visible_restore_save'] for item in checks if 'visible_restore_save' in item] == [False, True, False]
    assert len(launches) == 2 and len(closes) == 3
    assert checks[-1] == {'disabled_setting_persisted_on_reopen': 'PASS'}
    assert json.loads(settings.read_text())['restore_unfinished_tasks'] is False
