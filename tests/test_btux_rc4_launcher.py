"""Generated CMD works with inherited Core modules and retains failure codes."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows product entry')
@pytest.mark.parametrize('exit_code, expected_code', [(0, 0), (17, 1)])
@pytest.mark.parametrize('rc', ['RC4', 'RC5', 'RC6'])
def test_generated_entry_isolates_ps5_modules_and_preserves_exit(tmp_path, monkeypatch, exit_code, expected_code, rc):
    source = Path(__file__).resolve().parents[1] / 'scripts/make_rc4_real_task_entry.py'
    spec = importlib.util.spec_from_file_location('rc4_entry_test', source)
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    monkeypatch.setattr(generator, 'ROOT', tmp_path)
    scripts = tmp_path / 'scripts'; scripts.mkdir()
    # This fixture verifies the SHA guard and CMD process, without starting a GUI.
    (scripts / 'launch_btux_rc4_real_task.ps1').write_text(
        "param([string]$Entry,[string]$EntrySHA256)\n$ErrorActionPreference='Stop'\n"
        "if ((Get-FileHash -LiteralPath $Entry -Algorithm SHA256).Hash.ToLowerInvariant() -cne $EntrySHA256) { throw 'Entry mismatch' }\n"
        "Write-Output ('RC4_MODULE=' + (Get-Command Get-FileHash).Module.Path)\n"
        "Write-Output 'RC4_CMD_FIXTURE_PASS'\nexit " + str(exit_code) + '\n', encoding='ascii')
    candidate = tmp_path / ('dist/candidates/MediaDock-BT-UX-Beta2-' + rc + '-test1008')
    candidate.mkdir(parents=True)
    member = candidate / 'MediaDock.exe'; member.write_bytes(b'not executed')
    binding = tmp_path / 'binding.json'
    binding.write_text(json.dumps({'candidate': str(candidate), 'files': [{
        'path': member.name, 'bytes': member.stat().st_size,
        'sha256': hashlib.sha256(member.read_bytes()).hexdigest()}]}), encoding='utf-8')
    (tmp_path / '.cache/btux').mkdir(parents=True)
    monkeypatch.setattr(sys, 'argv', ['entry', '--rc', rc, '--id', 'test1008', '--binding', str(binding),
        '--binding-sha256', hashlib.sha256(binding.read_bytes()).hexdigest()])
    generator.main()
    launcher = tmp_path / ('.cache/btux/' + rc.lower() + '-delivery-test1008/START-' + rc + '.cmd')
    env = dict(os.environ)
    # An incompatible module directory must not override the system PS5 modules.
    env['PSModulePath'] = str(tmp_path / 'incompatible-core-modules')
    result = subprocess.run(['cmd.exe', '/d', '/c', str(launcher)], env=env,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    # PS5 -Command normalizes a failing invoked script to process exit 1.
    # The CMD must retain that process failure after its pause.
    assert result.returncode == expected_code, result.stdout
    assert b'RC4_CMD_FIXTURE_PASS' in result.stdout, result.stdout
    expected_module = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/Modules/Microsoft.PowerShell.Utility/Microsoft.PowerShell.Utility.psd1'
    assert expected_module.as_posix().replace('/', '\\').encode('ascii').lower() in result.stdout.lower(), result.stdout
    assert not (tmp_path / ('.cache/btux/' + rc.lower() + '-real-task-acceptance-test1008')).exists()
