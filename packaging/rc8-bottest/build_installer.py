"""Package frozen input bytes only. No product compilation or dependency update."""
from __future__ import annotations
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
WORK = ROOT / '.cache/btux/rc8-installer1009a'
OUTPUT = ROOT / 'dist/installers/MediaDock-0.3.0-beta2-RC8-BOTTEST'
CANDIDATE = ROOT / 'dist/candidates/MediaDock-BT-UX-Beta2-RC8-uxrc8stab1009b'
COMMIT = '36bbfbca8ab2b5fd4fa1099f0453e5740adb2c2b'
BINDING_SHA = '6367a70f1ff88b3b66779fc502e90eab6d2281fdca74f33fb03733fb29ab4d63'
FIXED = {
    'MediaDock.exe': '8bed1c7f6e91cf7bc9064acc45c02788d19c4c67e3826cbc44b7e082e70de80f',
    'tools/bt_host/BtEngineHost.exe': '72a1b6e945725050938ab6881e7901783a2f0e0c80afa0e779c9ca4a9f669461',
    'tools/manifest.json': '975ec4cd05833d9f4a6a7f32a752d8f22938b5fbf9205233e87b0f3b25c0b5c9',
    'tools/bt_host/inventory.json': '009cce5528a81961a35c980f1168104bf3fab4cfc7d059a7f1217701bb6e8617',
}
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'src')]
from verify_btux_rc3_package import start_owned
from verify_bt_public import finish_job

def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

def git(*arguments):
    return subprocess.check_output(['git', '-C', str(ROOT), *arguments], text=True).strip()

def verify(directory, files, *, exact=False):
    expected = set()
    for record in files:
        relative = Path(record['path'])
        if relative.is_absolute() or '..' in relative.parts or ':' in record['path'] or '\\' in record['path']:
            raise ValueError('Unsafe input member')
        path = directory / relative
        if path.is_symlink() or not path.resolve(strict=True).is_relative_to(directory.resolve()):
            raise ValueError('Input path escaped')
        assert path.stat().st_size == record['bytes'] and sha(path) == record['sha256'], record['path']
        expected.add(record['path'])
    assert len(expected) == 38
    if exact:
        assert {p.relative_to(directory).as_posix() for p in directory.rglob('*') if p.is_file()} == expected

def owned(command, log, timeout=240):
    process, job, output = start_owned(command, ROOT, dict(os.environ), WORK / log)
    try:
        code = process.wait(timeout=timeout)
        cleanup = finish_job(job, process, False)
        assert code == 0 and not cleanup['terminated'] and cleanup['active_after_cleanup'] == 0
        return {'exit_code': code, 'job': cleanup, 'stdout_sha256': sha(WORK / log)}
    except BaseException:
        finish_job(job, process, True)
        raise
    finally:
        job.close(); output.close()

def main():
    assert not ctypes.windll.shell32.IsUserAnAdmin(), 'Ordinary user required'
    assert git('rev-parse', 'HEAD') == COMMIT and not git('status', '--porcelain', '--untracked-files=no')
    binding_path = ROOT / '.cache/btux/uxrc8stab1009b-binding.json'
    assert sha(binding_path) == BINDING_SHA
    binding = json.loads(binding_path.read_text(encoding='utf-8-sig'))
    assert binding['commit'] == COMMIT and Path(binding['candidate']).resolve() == CANDIDATE.resolve()
    verify(CANDIDATE, binding['files'], exact=True)
    for name, expected in FIXED.items():
        assert sha(CANDIDATE / name) == expected
    compiler_record = json.loads((WORK / 'compiler-provision.json').read_text())
    compiler = ROOT / 'tools/installer-build/inno-6.7.3/ISCC.exe'
    assert compiler_record['status'] == 'PASS' and sha(compiler) == compiler_record['compiler_sha256']
    licenses = WORK / 'licenses2'
    assert (licenses / 'license-provenance.json').is_file()
    for record in json.loads((licenses / 'license-provenance.json').read_text()):
        assert sha(licenses / record['file']) == record['sha256']
    if OUTPUT.exists() or (WORK / 'payload').exists() or (WORK / 'build-result.json').exists():
        raise FileExistsError('Fresh output/payload/receipt required')
    payload = WORK / 'payload'; payload.mkdir()
    for record in binding['files']:
        path = payload / record['path']; path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(CANDIDATE / record['path'], path)
    shutil.copytree(licenses, payload / 'licenses')
    shutil.copyfile(compiler.parent / 'license.txt', payload / 'licenses/Inno-Setup-6.7.3-license.txt')
    for name in ('Launch-MediaDock.ps1', 'LauncherJob.cs', 'README-BOT-TEST.md', 'LICENSE-AUDIT.md'):
        shutil.copyfile(HERE / name, payload / name)
    inventory = {'family': 'MediaDock-RC8-BOTTEST', 'commit': COMMIT, 'version': '0.3.0-beta2', 'ipc': 3,
                 'data_namespace': 'RC8', 'binding_sha256': BINDING_SHA, 'files': binding['files']}
    (payload / 'rc8-input-inventory.json').write_text(json.dumps(inventory, indent=2) + '\n', encoding='utf-8')
    (payload / 'START-MediaDock.cmd').write_text('@echo off\r\n"%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%~dp0Launch-MediaDock.ps1"\r\nexit /b %errorlevel%\r\n', encoding='ascii', newline='')
    (payload / 'INSTALLER-NOTICE.txt').write_text('MediaDock 0.3.0-beta2 RC8 BOT TEST BUILD\nPre-release / Testing - unsigned, not a SEALED release.\nNETWORK_FIELD_VALIDATION = PARTIAL\nUse the START entry for isolated persistent data. Uninstall preserves all user data.\nNo public BT is automatically enabled. No associations, startup or firewall changes.\nLicense text supplementation is not full redistribution certification; see LICENSE-AUDIT.md.\n', encoding='utf-8')
    verify(payload, binding['files'])
    OUTPUT.mkdir(parents=True)
    result = {'status': 'RUNNING', 'commit': COMMIT, 'input_binding_sha256': BINDING_SHA, 'input_core_files': 38,
              'product_rebuilt': False, 'unsigned': True, 'compiler': compiler_record, 'license_audit': 'TEXTS_SUPPLEMENTED_WITH_DISTRIBUTION_GAPS_DISCLOSED'}
    try:
        result['compile'] = owned([str(compiler), '/DPayload=' + str(payload), '/DOutput=' + str(OUTPUT), str(HERE / 'installer.iss')], 'iscc.stdout')
        portable_payload = WORK / 'portable-payload'
        shutil.copytree(payload, portable_payload)
        inventory['data_namespace'] = 'RC8-Portable'
        (portable_payload / 'rc8-input-inventory.json').write_text(json.dumps(inventory, indent=2) + '\n', encoding='utf-8')
        zipped = OUTPUT / 'MediaDock-0.3.0-beta2-RC8-Portable.zip'
        with zipfile.ZipFile(zipped, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for path in sorted(portable_payload.rglob('*')):
                if path.is_file():
                    archive.write(path, path.relative_to(portable_payload).as_posix())
        for name in ('README-BOT-TEST.md', 'LICENSE-AUDIT.md'):
            shutil.copyfile(HERE / name, OUTPUT / name)
        result['artifacts'] = [{'path': p.name, 'bytes': p.stat().st_size, 'sha256': sha(p)} for p in sorted(OUTPUT.iterdir()) if p.suffix in {'.exe', '.zip'}]
        assert len(result['artifacts']) == 2
        verify(CANDIDATE, binding['files'], exact=True)
        assert git('rev-parse', 'HEAD') == COMMIT and not git('status', '--porcelain', '--untracked-files=no')
        result['status'] = 'BUILD_PASS_TESTS_NOT_EXECUTED'
    except Exception as error:
        result.update(status='FAIL', error=repr(error)); raise
    finally:
        (WORK / 'build-result.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'status': result['status'], 'artifacts': result['artifacts']}))

if __name__ == '__main__':
    main()
