"""Provision the signed official compiler in project-local portable mode only."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import winreg

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / '.cache/btux/rc8-installer1009a'
DOWNLOAD = ROOT / 'tools/installer-build/downloads/innosetup-6.7.3.exe'
TOOL = ROOT / 'tools/installer-build/inno-6.7.3'
EXPECTED = '9c73c3bae7ed48d44112a0f48e66742c00090bdb5bef71d9d3c056c66e97b732'
PS5 = Path(os.environ['SYSTEMROOT']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'src')]
from verify_btux_rc3_package import start_owned
from verify_bt_public import finish_job


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def registry():
    result = {}
    for name in ('Inno Setup 6_is1', 'Inno Setup 7_is1'):
        for hive, label in ((winreg.HKEY_CURRENT_USER, 'HKCU'), (winreg.HKEY_LOCAL_MACHINE, 'HKLM')):
            for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
                path = 'Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\' + name
                try:
                    with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as key:
                        values = []
                        index = 0
                        while True:
                            try:
                                values.append(winreg.EnumValue(key, index))
                            except OSError as error:
                                if error.winerror == 259:
                                    break
                                raise
                            index += 1
                        result[f'{label}:{view}:{name}'] = sorted(values)
                except FileNotFoundError:
                    result[f'{label}:{view}:{name}'] = None
    return hashlib.sha256(json.dumps(result, sort_keys=True, default=str).encode()).hexdigest()


def main():
    if ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError('Run as an ordinary unelevated user; no administrator provisioning')
    if ROOT != Path('D:/Codex/MediaDock').resolve() or sha(DOWNLOAD) != EXPECTED:
        raise RuntimeError('Frozen compiler download/root mismatch')
    if TOOL.exists() or (WORK / 'compiler-provision.json').exists():
        raise FileExistsError('Fresh isolated compiler target and receipt required')
    WORK.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PSModulePath=str(PS5.parent / 'Modules'))
    command = (
        "$s=Get-AuthenticodeSignature -LiteralPath '" + str(DOWNLOAD).replace("'", "''") + "';"
        "$o=@{status=[string]$s.Status;subject=$s.SignerCertificate.Subject;"
        "thumbprint=$s.SignerCertificate.Thumbprint};$o|ConvertTo-Json -Compress"
    )
    signature = subprocess.run([str(PS5), '-NoProfile', '-NonInteractive', '-Command', command],
                               env=env, capture_output=True, timeout=30,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    (WORK / 'compiler-signature.stdout').write_bytes(signature.stdout)
    (WORK / 'compiler-signature.stderr').write_bytes(signature.stderr)
    signature.check_returncode()
    check = json.loads(signature.stdout.decode('utf-8-sig'))
    if check['status'] != 'Valid' or 'Pyrsys B.V.' not in check['subject']:
        raise RuntimeError('Official compiler signature not valid')
    before = registry()
    arguments = [str(DOWNLOAD), '/PORTABLE=1', '/CURRENTUSER', '/NOICONS', '/TASKS=',
                 '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-',
                 '/DIR=' + str(TOOL), '/LOG=' + str(WORK / 'compiler-portable.log')]
    result = {'status': 'RUNNING', 'download_sha256': EXPECTED, 'signature': check,
              'mode': 'official /PORTABLE=1 /CURRENTUSER', 'tool_root': str(TOOL),
              'registry_before_sha256': before, 'ordinary_user': True}
    process = job = output = None
    errors = []
    try:
        process, job, output = start_owned(arguments, ROOT, env, WORK / 'compiler-portable.stdout')
        result['exit_code'] = process.wait(timeout=180)
        if result['exit_code']:
            raise RuntimeError('Compiler installer returned nonzero')
        result['job'] = finish_job(job, process, False)
        if result['job']['terminated']:
            raise RuntimeError('Compiler installer required forced tree cleanup')
        compiler = TOOL / 'ISCC.exe'
        if not compiler.is_file() or list(TOOL.glob('unins*.exe')):
            raise RuntimeError('Compiler absent or uninstaller created in portable mode')
        result['compiler_sha256'] = sha(compiler)
    except Exception as error:
        errors.append(type(error).__name__ + ': ' + str(error))
    finally:
        if job is not None and 'job' not in result:
            try:
                result['job'] = finish_job(job, process, True)
            except Exception as error:
                errors.append('Tree cleanup: ' + repr(error))
        for resource in (job, output):
            if resource is not None:
                try:
                    resource.close()
                except Exception as error:
                    errors.append('Resource close: ' + repr(error))
        # Capture the post-state even on failure, after owned descendants are gone.
        try:
            result['registry_after_sha256'] = registry()
            if result['registry_after_sha256'] != before:
                errors.append('Portable provisioning changed compiler uninstall registry')
        except Exception as error:
            errors.append('Registry post-state: ' + repr(error))
        stdout = WORK / 'compiler-portable.stdout'
        if stdout.exists():
            result['combined_stdout'] = {'bytes': stdout.stat().st_size, 'sha256': sha(stdout)}
        result.update(status='FAIL' if errors else 'PASS', errors=errors)
        (WORK / 'compiler-provision.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    if errors:
        raise RuntimeError('; '.join(errors))
    print(json.dumps({'status': result['status'], 'tool_root': str(TOOL),
                      'compiler_sha256': result['compiler_sha256']}))


if __name__ == '__main__':
    main()
