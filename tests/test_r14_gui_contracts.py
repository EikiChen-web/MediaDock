"""Offline regression of the R12 GUI findings; no real media or Host work."""
from copy import deepcopy

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy

from mediadock.core.bt_transfer import make_bt_task
from mediadock.core.process_manager import ProcessManager
from mediadock.core.analyzer import build_analysis_arguments
from mediadock.core.command_builder import CommandBuilder, validate_custom_arguments, UnsafeCustomArgumentError
from mediadock.models.settings import AppSettings
from mediadock.ui.bt_file_model import BtFileModel
from mediadock.ui.task_model import TaskListModel
from test_aria2_ui import backend, qapp
from test_bt_core import metadata


def eleven_files():
    meta = metadata()
    meta['files'] = [dict(index=i, path='subs/' + name, size=10,
                          pad=False, symlink=False) for i, name in enumerate(
        ['poster.jpg', 'de.srt', 'fr.srt', 'nl.srt', 'pl.srt',
         'a.srt', 'b.srt', 'c.srt', 'd.srt', 'e.srt', 'f.srt'])]
    return meta


def role(model, key, name):
    row = next(i for i, node in enumerate(model.rows) if node['key'] == key)
    number = next(k for k, v in model.roles.items() if v == name.encode())
    return model.data(model.index(row), number)


def test_initial_zero_progress_selection_is_atomic_and_reopen_matches_manager(backend, tmp_path):
    meta = eleven_files(); choices = [0, 4, 7] + [0] * 8
    task = backend._queue.enqueue(make_bt_task(meta, str(tmp_path), choices, 'loopback'), start=False)
    original = deepcopy(backend._queue.get_task(task['id']))
    model = backend.btDetailFiles
    observed = []
    model.modelReset.connect(lambda: observed.append(list(model.choices)))
    for _ in range(2):
        backend.openTaskDetails(task['id'])
        assert observed[-1] == choices, 'reset must publish persisted choices, never defaults'
        assert role(model, 'subs', 'checkState') == 1
        assert role(model, 'subs/poster.jpg', 'selected') is False
        assert role(model, 'subs/fr.srt', 'priority') == 7
        backend.closeTaskDetails()
    assert backend.btController.openFiles(task['id'])
    assert backend.btController.managed_files.choices == model.choices == choices
    assert backend._queue.get_task(task['id']) == original


def test_priority_application_notifies_roles_and_is_generation_bound(qapp):
    model = BtFileModel(); model.reset(eleven_files()['files'])
    old = model.generation
    changes = QSignalSpy(model.dataChanged)
    assert model.apply_priorities([0, 4, 7] + [0] * 8, old)
    assert changes.count() == 1
    assert {Qt.UserRole + n for n in (2, 10, 15, 18)} <= set(changes.at(0)[2])
    model.reset(eleven_files()['files'])
    assert not model.apply_priorities([0] * 11, old)
    assert model.choices == [4] * 11


@pytest.mark.parametrize('bad', [[4], [True] * 11, [1] * 11, ['4'] * 11])
def test_invalid_priority_vector_is_atomic(qapp, bad):
    model = BtFileModel(); model.reset(eleven_files()['files'])
    before = deepcopy(model.files), list(model.choices), model.generation
    with pytest.raises(ValueError):
        model.reset(eleven_files()['files'], bad)
    assert (model.files, model.choices, model.generation) == before


def test_pad_and_bad_native_index_rejected_without_mutation(qapp):
    files = metadata()['files']; files[1]['pad'] = True
    model = BtFileModel(); model.reset(files, [4, 0])
    assert 'folder/b.bin' not in model.nodes
    with pytest.raises(ValueError): model.apply_priorities([4, 7], model.generation)
    files[1]['index'] = 0
    with pytest.raises(ValueError): model.reset(files)
    assert model.choices == [4, 0]


@pytest.mark.parametrize('status,live', [('completed', False), ('cancelled', False),
    ('failed', False), ('paused', False), ('pending', False),
    ('downloading', True), ('sharing', True), ('checking', True)])
def test_bt_summary_does_not_call_historical_snapshot_current(status, live, tmp_path):
    task = make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback')
    task['status'] = status
    task['raw_options']['bt'].update(connected_peers=6, connected_seeds=3, upload_rate=42)
    model = TaskListModel([task])
    value = model.data(model.index(0), model.TypeSummaryRole)
    assert ('已连接 6' in value) is live
    assert task['raw_options']['bt']['connected_peers'] == 6


@pytest.mark.parametrize('error', [None, '', '具体错误 token=private-test-value'])
def test_bt_error_none_and_valid_redacted_error(backend, tmp_path, error):
    task = make_bt_task(metadata(), str(tmp_path), [4, 0], 'loopback')
    task['error_message'] = error
    task = backend._queue.enqueue(task, start=False)
    backend.openTaskDetails(task['id'])
    text = backend.btDetails['error']
    assert text != 'None' and 'private-test-value' not in text
    assert bool(text) == bool(error)


class BytesProcess:
    def __init__(self): self.out = b''; self.err = b''
    def readAllStandardOutput(self): result, self.out = self.out, b''; return result
    def readAllStandardError(self): result, self.err = self.err, b''; return result


def test_process_incremental_utf8_separate_channels_and_invalid_byte(qapp):
    manager = ProcessManager(); process = BytesProcess(); manager._process = process
    out, err = [], []
    manager.stdoutLine.connect(out.append); manager.stderrLine.connect(err.append)
    encoded = '中文完成\n'.encode()
    for byte in encoded:
        process.out = bytes([byte]); manager._read_stdout()
    for chunk in [b'ERROR: ', '失败'.encode()[:2], '失败'.encode()[2:], b' \xff\n']:
        process.err = chunk; manager._read_stderr()
    assert out == ['中文完成']
    assert err == ['ERROR: 失败 \\xff']
    assert '\ufffd' not in ''.join(out + err)
    process.out = b'\xe4'; manager._read_stdout()
    manager._on_finished(0, 0)
    assert out[-1] == '\\xe4'


def test_analysis_failure_does_not_repeat_streamed_stderr(backend):
    backend._log.clear()
    backend._analyzer._on_stderr('ERROR: HTTP Error 404: Not Found')
    backend._analysis_failed('unknown', '分析失败，请查看日志', 'ERROR: HTTP Error 404: Not Found')
    assert backend.logsText.count('ERROR: HTTP Error 404: Not Found') == 1
    assert '分析失败，请查看日志' in backend.logsText


def test_encoding_contract_for_analysis_and_download():
    settings = AppSettings(); settings.network.youtube_require_proxy = False
    builder = CommandBuilder(settings)
    commands = [build_analysis_arguments('https://example.test/offline'),
                builder.build_analysis_command('https://example.test/offline')[1:],
                builder.build_process_command('https://example.test/offline').args]
    for args in commands:
        assert args[args.index('--encoding') + 1] == 'utf-8'
    with pytest.raises(UnsafeCustomArgumentError):
        validate_custom_arguments(['--encoding=gbk'])


def test_process_streams_redact_secrets_and_decoder_reset(qapp):
    manager = ProcessManager(); process = BytesProcess(); manager._process = process
    raw, safe = [], []
    manager.rawStderrLine.connect(raw.append); manager.stderrLine.connect(safe.append)
    process.err = b'Authorization: Bearer r14-fictional-secret\n'
    manager._read_stderr()
    assert 'r14-fictional-secret' in raw[0] and 'r14-fictional-secret' not in safe[0]
    process.err = b'\xe4'; manager._read_stderr()
    manager._reset_decoders()
    process.err = '新会话\n'.encode(); manager._read_stderr()
    assert safe[-1] == '新会话'


def test_analysis_failed_start_retains_detail_once(backend):
    backend._log.clear()
    backend._analyzer._on_failed_to_start('r14 offline start diagnostic')
    assert backend.logsText.count('r14 offline start diagnostic') == 1
