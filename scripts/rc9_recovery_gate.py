"""C1 through actual owned GUI controls, with passive same-database observations.

Called by the existing RC8 owned-window harness; no product methods are patched.
Only the initial, self-owned fixture tasks receive explicit Start operations.
Reopened running tasks must transfer without any Resume/Start operation.
"""
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import time

from mediadock.core.recovery_intent import EXIT_INTENT


def run_gate(*, data, work, demo, bt_ids, http_id, video_id, args,
             action, capture, close_gui, launch, until, tasks, digest, checks, result):
    running = {bt_ids[0], http_id, video_id}
    manual = bt_ids[1]
    never = set(bt_ids[2:])
    restore_saves = 0

    def records():
        with closing(sqlite3.connect((data / 'mediadock.db').as_uri() + '?mode=ro', uri=True, timeout=.5)) as connection:
            connection.row_factory = sqlite3.Row
            return {row['id']: {**dict(row), 'options': json.loads(row['raw_options_json'])}
                    for row in connection.execute('SELECT * FROM tasks')}

    def save_restore(checked):
        nonlocal restore_saves
        restore_saves += 1
        action({'action': 'invoke', 'id_suffix': 'settingsEntry'})
        # General is the initial settings page, and this control is in its
        # initial viewport. Toggle exactly once when the desired state differs.
        action({'action': 'toggle', 'id_suffix': 'settingsRestoreTasks', 'checked': checked}, settings=True)
        capture(f'restore-{restore_saves}-' + str(checked).lower(), settings=True)
        action({'action': 'invoke', 'id_suffix': 'settingsSave'}, settings=True)
        # SettingsService persists this model field as an explicit flat key.
        # Require the stored boolean, never a default or nested projection.
        until(lambda: json.loads((data / 'settings.json').read_text(encoding='utf-8'))
              ['restore_unfinished_tasks'] is checked)
        checks.append({'visible_restore_save': checked, 'persisted': True})

    def controls_unchanged(rows, held):
        assert rows[manual]['status'] == 'paused'
        assert rows[manual]['downloaded_bytes'] == held[manual]['downloaded_bytes']
        assert rows[manual]['options']['bt']['attempt'] == held[manual]['options']['bt']['attempt']
        assert not rows[manual]['options'].get(EXIT_INTENT)
        for identity in never:
            assert rows[identity]['downloaded_bytes'] == 0
            assert rows[identity]['options']['bt']['attempt'] == 0
            assert rows[identity]['status'] in {'paused', 'pending'}
            assert not rows[identity]['options'].get(EXIT_INTENT)

    save_restore(False)
    save_restore(True)
    # Establish an actual manual pause, including partial BT payload. The
    # remaining two BT rows are never started, with native attempt zero.
    action({'action': 'invoke', 'id_suffix': 'btWorkspaceEntry'})
    action({'action': 'invoke', 'id_suffix': 'taskPrimaryAction', 'task_id': manual, 'queue_kind': 'bt'})
    until(lambda: records()[manual]['downloaded_bytes'] > 16384, 60)
    action({'action': 'invoke', 'id_suffix': 'taskPrimaryAction', 'task_id': manual, 'queue_kind': 'bt'})
    until(lambda: records()[manual]['status'] == 'paused'
          and records()[manual]['options']['bt']['phase'] == 'paused'
          and records()[manual]['options']['bt']['resume_generation'] > 0, 30)
    held = records()
    controls_unchanged(held, held)
    for kind, identity in (('http', http_id), ('video', video_id), ('bt', bt_ids[0])):
        action({'action': 'invoke', 'id_suffix': kind + 'WorkspaceEntry'})
        action({'action': 'invoke', 'id_suffix': 'taskPrimaryAction', 'task_id': identity, 'queue_kind': kind})
    until(lambda: all(records()[i]['downloaded_bytes'] > 16384 for i in running), 60)
    started = records()
    # A complete three-engine scene, not an empty QML window, stays responsive
    # while Settings saves and workspace switches use the normal UI.
    deadline = time.monotonic() + args.seconds
    while time.monotonic() < deadline:
        for kind in ('http', 'video', 'bt'):
            action({'action': 'invoke', 'id_suffix': kind + 'WorkspaceEntry'})
        now = records()
        assert all(now[i]['status'] in {'downloading', 'analyzing', 'merging', 'checking'} for i in running)
        controls_unchanged(now, held)
        time.sleep(.5)
    before = records()
    assert all(before[i]['downloaded_bytes'] > started[i]['downloaded_bytes'] for i in running)
    checks.append({'three_engine_overlap_growth': {i: before[i]['downloaded_bytes'] - started[i]['downloaded_bytes'] for i in running}})
    capture('before-normal-exit')
    close_gui()
    saved = records()
    assert set(saved) == set(before)
    for identity in running:
        assert saved[identity]['status'] == 'paused'
        marker = saved[identity]['options'][EXIT_INTENT]
        assert marker['task_id'] == identity and marker['confirmed'] is True and marker['stop_confirmed'] is True
        assert saved[identity]['downloaded_bytes'] >= before[identity]['downloaded_bytes']
    controls_unchanged(saved, held)
    # Keep a bounded, URL-free projection of the saved task identity and consent.
    result['normal_exit_checkpoint'] = [{'id': i, 'engine': saved[i]['engine'],
        'bytes': saved[i]['downloaded_bytes'], 'intent': saved[i]['options'][EXIT_INTENT]} for i in sorted(running)]
    launch()
    until(lambda: all(records()[i]['downloaded_bytes'] > saved[i]['downloaded_bytes'] + 32768 for i in running), 90)
    reopened = records()
    assert set(reopened) == set(saved)
    controls_unchanged(reopened, held)
    for identity in running:
        assert not reopened[identity]['options'].get(EXIT_INTENT)  # Consumed once.
    assert reopened[bt_ids[0]]['options']['bt']['attempt'] == saved[bt_ids[0]]['options']['bt']['attempt'] + 1
    checks.append({'same_database_automatic_three_engine_payload': 'PASS',
                   'no_start_or_resume_after_reopen': True,
                   'manual_pause_preserved': True, 'never_started_preserved': True})
    capture('automatic-recovery')
    # Remove only our BT rate limit through visible Settings; do not Start or
    # Resume any row. HTTP/video fixture responses remain rate bounded.
    action({'action': 'invoke', 'id_suffix': 'settingsEntry'})
    action({'action': 'invoke', 'name': 'BT / Magnet'}, settings=True)
    action({'action': 'number', 'id_suffix': 'settingsbtDownloadLimit', 'value': 0}, settings=True)
    action({'action': 'invoke', 'id_suffix': 'settingsSave'}, settings=True)
    until(lambda: all(records()[i]['status'] == 'completed' for i in running), 480)
    finished = records()
    controls_unchanged(finished, held)
    bt_root = Path(finished[bt_ids[0]]['options']['bt']['root'])
    for name, expected in demo['seasons'][0]['sha256'].items():
        target = bt_root / name
        assert target.resolve(strict=True).is_relative_to(data.resolve()) and digest(target) == expected
    for identity, expected in ((http_id, demo['ordinary_sha256']), (video_id, demo['media_sha256'])):
        target = Path(finished[identity]['final_filepath'])
        assert target.resolve(strict=True).is_relative_to(data.resolve()) and digest(target) == expected
    for record in demo['seasons']:
        assert digest(record['path']) == record['metainfo_sha256']
    checks.append({'final_sha256': 'PASS', 'bt_files': 47, 'http': 'PASS', 'video': 'PASS', 'original_torrents_unchanged': True})
    # Verify the visibly saved setting persists on another normal reopen;
    # inactive controls remain inactive, with complete rows unchanged.
    save_restore(False)
    close_gui()
    launch()
    time.sleep(2)
    disabled = records()
    controls_unchanged(disabled, held)
    assert all(disabled[i]['status'] == 'completed' for i in running)
    assert json.loads((data / 'settings.json').read_text(encoding='utf-8'))['restore_unfinished_tasks'] is False
    capture('disabled-setting-reopen')
    checks.append({'disabled_setting_persisted_on_reopen': 'PASS'})
    close_gui()
