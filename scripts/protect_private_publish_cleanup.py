"""Freeze/read back local assets for source-only cleanup; never write targets."""
import argparse
import hashlib
import json
import os
from pathlib import Path

from audit_private_publish import ROOT, BASELINE, git, digest

WORK = ROOT / '.cache/github-cleanup-20261009a'


def git_records():
    index = Path(git('rev-parse', '--git-path', 'index').decode().strip())
    if not index.is_absolute():
        index = ROOT / index
    return {
        'HEAD': git('rev-parse', 'HEAD'),
        'index': index.read_bytes(),
        'refs': git('for-each-ref', '--format=%(refname) %(objecttype) %(objectname)'),
        'tags': git('show-ref', '--tags', '-d'),
        'reflogs': git('reflog', 'show', '--all', '--format=%H %gD %gs'),
    }


def roots(local_root):
    result = [ROOT / 'dist', ROOT / '.data', ROOT / '.cache/btux',
              ROOT / 'tests/fixtures', ROOT / 'packaging/rc8-bottest']
    result.extend(sorted(local_root.glob('MediaDock*')))
    return result


def inventory(local_root):
    result = {}
    def fail(error):
        raise error
    for root in roots(local_root):
        if not root.exists():
            continue
        assert root.is_dir() and not root.is_symlink() and not root.is_junction()
        for directory, children, files in os.walk(root, followlinks=False, onerror=fail):
            here = Path(directory)
            for child in children:
                entry = here / child
                if entry.is_symlink() or entry.is_junction():
                    raise RuntimeError('Protection refuses links/junctions')
            for name in sorted(files):
                path = here / name
                assert not path.is_symlink()
                before = path.stat()
                with path.open('rb') as stream:
                    sha = hashlib.file_digest(stream, 'sha256').hexdigest()
                after = path.stat()
                assert (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
                # Canonical paths stay local in this ignored receipt, not console.
                result[str(path)] = {'bytes': after.st_size, 'sha256': sha}
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['freeze', 'verify'])
    parser.add_argument('--allow-staged-index', action='store_true')
    parser.add_argument('--local-appdata', required=True)
    args = parser.parse_args()
    local_root = Path(args.local_appdata).resolve(strict=True)
    assert local_root.is_dir() and local_root.name.lower() == 'local'
    assert local_root.parent.name.lower() == 'appdata'
    assert Path(os.environ['LOCALAPPDATA']).resolve(strict=True) == local_root, 'Host profile binding mismatch'
    assert (local_root / 'MediaDock').is_dir(), 'Expected existing user data root missing'
    WORK.mkdir(parents=True, exist_ok=True)
    baseline = WORK / 'protection.json'
    records = git_records()
    assert records['HEAD'].strip().decode() == BASELINE
    if args.mode == 'freeze':
        assert not baseline.exists()
        for key, data in records.items():
            with (WORK / (key + '.before.raw')).open('xb') as stream:
                stream.write(data)
        files = inventory(local_root)
        assert git_records() == records
        receipt = {'git_sha256': {key: digest(value) for key, value in records.items()},
                   'local_appdata_binding': str(local_root),
                   'files': files, 'scope': 'dist including all candidates/installers; owned data roots; BT UX evidence; fixtures; original packaging sources'}
        with baseline.open('x', encoding='utf-8') as stream:
            json.dump(receipt, stream, indent=2); stream.write('\n')
    else:
        receipt = json.loads(baseline.read_text(encoding='utf-8'))
        assert receipt['local_appdata_binding'] == str(local_root)
        for key, data in records.items():
            if key == 'index' and args.allow_staged_index:
                continue
            assert digest(data) == receipt['git_sha256'][key], key
        assert inventory(local_root) == receipt['files'], 'Protected files changed'
        assert git_records() == records
        output = WORK / 'protection-final.json'
        with output.open('x', encoding='utf-8') as stream:
            json.dump({'status': 'MATCH', 'files': len(receipt['files']),
                       'bytes': sum(row['bytes'] for row in receipt['files'].values()),
                       'git_sha256': {key: digest(value) for key, value in records.items()},
                       'index_changed_by_explicit_staging': args.allow_staged_index,
                       'baseline_sha256': digest(baseline.read_bytes())}, stream, indent=2)
    print(json.dumps({'mode': args.mode, 'files': len(receipt['files']),
                      'bytes': sum(row['bytes'] for row in receipt['files'].values())}))


if __name__ == '__main__':
    main()
