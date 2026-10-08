"""Create a SHA-bound PowerShell product entry with a fixed independent data root."""
import argparse
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--id', required=True)
    parser.add_argument('--rc', choices=['RC4', 'RC5', 'RC6', 'RC7', 'RC8'], default='RC4')
    parser.add_argument('--binding', required=True)
    parser.add_argument('--binding-sha256', required=True)
    parser.add_argument('--kind', choices=['delivery', 'automation'], default='delivery')
    args = parser.parse_args()
    if not re.fullmatch(r'[a-z0-9]{4,20}', args.id) or not re.fullmatch(r'[0-9a-f]{64}', args.binding_sha256):
        raise ValueError('Invalid entry identity')
    binding = Path(args.binding).resolve(strict=True)
    if digest(binding) != args.binding_sha256:
        raise ValueError('Binding SHA mismatch')
    value = json.loads(binding.read_text(encoding='utf-8'))
    candidate = ROOT / 'dist/candidates' / ('MediaDock-BT-UX-Beta2-' + args.rc + '-' + args.id)
    if Path(value['candidate']) != candidate:
        raise ValueError('Binding belongs to another candidate')
    for record in value['files']:
        member = candidate / record['path']
        if not member.resolve(strict=True).is_relative_to(candidate.resolve(strict=True)) or member.stat().st_size != record['bytes'] or digest(member) != record['sha256']:
            raise ValueError('Candidate differs from binding')
    prefix = args.rc.lower()
    directory = ROOT / '.cache/btux' / (prefix + '-' + args.kind + '-' + args.id)
    data = ROOT / '.cache/btux' / (prefix + '-real-task-acceptance-' + args.id if args.kind == 'delivery' else prefix + '-automation-data-' + args.id)
    if directory.exists() or data.exists():
        raise FileExistsError('Fresh entry and data paths required; never replace an existing entry/database')
    directory.mkdir()
    script = directory / ('Launch-' + args.rc + '.ps1')
    script.write_bytes((ROOT / 'scripts/launch_btux_rc4_real_task.ps1').read_bytes())
    entry = directory / 'entry.json'
    with entry.open('x', encoding='utf-8') as stream:
        json.dump({'schema': 1, 'rc': args.rc, 'version': '0.3.0-beta2', 'ipc': 3, 'binding': str(binding),
                   'binding_sha256': args.binding_sha256, 'script_sha256': digest(script), 'data_root': str(data)}, stream, indent=2)
    entry_sha = digest(entry)
    def quoted(path):
        return "'" + str(path).replace("'", "''") + "'"
    command = ("$ErrorActionPreference='Stop'; if ((Get-FileHash -LiteralPath " + quoted(script)
               + " -Algorithm SHA256).Hash.ToLowerInvariant() -cne '" + digest(script)
               + "') { throw 'Launcher SHA256 mismatch' }; & " + quoted(script) + ' -Entry '
               + quoted(entry) + " -EntrySHA256 '" + entry_sha + "'")
    if any(character in command for character in ('%', '\r', '\n', '"')):
        raise ValueError('Unsafe CMD launcher quoting')
    launcher = directory / ('START-' + args.rc + '.cmd')
    with launcher.open('x', encoding='ascii', newline='') as stream:
        stream.write('@echo off\r\nsetlocal EnableExtensions DisableDelayedExpansion\r\n'
            'set "PSModulePath=%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\Modules"\r\n'
            '"%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -Command "' + command + '"\r\n'
            'set "RC4_EXIT_CODE=%ERRORLEVEL%"\r\nif not "%RC4_EXIT_CODE%"=="0" pause\r\nexit /b %RC4_EXIT_CODE%\r\n')
    instructions = directory / '使用说明.txt'
    instructions.write_text('如何首次启动\n双击 START-' + args.rc + '.cmd。固定验收数据目录：\n' + str(data)
        + '\n首次在设置中明确选择网络；然后导入真实、获授权的 torrent/Magnet、普通文件或视频任务。\n'
        + '\n如何关闭后重新打开——同一个入口即可\n关闭 MediaDock 后，再次双击同一 START-' + args.rc + '.cmd。会重用同一数据库、设置及恢复数据，不创建 demo。\n'
        + '\n首次创建的数据根独立于旧数据库。启动器不自动启用公网 BT，不创建或启动历史任务，不删除下载文件。\n'
        + 'NETWORK_FIELD_VALIDATION=PARTIAL。SOCKS 仅 TCP；未开放 SOCKS UDP、IPv6/uTP、web seed。\n', encoding='utf-8')
    result = {'launcher': str(launcher), 'launcher_sha256': digest(launcher), 'entry': str(entry),
              'entry_sha256': entry_sha, 'script': str(script), 'script_sha256': digest(script), 'data_root': str(data)}
    (directory / 'receipt.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
