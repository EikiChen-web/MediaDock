"""Freeze RC1/2/3, sealed releases, tags and historical BT UX evidence."""
import argparse
import hashlib
import json

from verify_btux_protected import ROOT, inventory


BASELINE = ROOT / '.cache/btux/rc4-protected-baseline.json'


def historical_files():
    records = []
    for path in sorted((ROOT / '.cache/btux').rglob('*')):
        # Compiler intermediate files are reproducible build scratch, not
        # evidence. Preserve all other historical receipts and fixture roots.
        relative = path.relative_to(ROOT).as_posix()
        if path == BASELINE or any(part.endswith(('.build', '.dist', '.onefile-build')) for part in path.parts):
            continue
        if path.is_symlink():
            raise RuntimeError('Historical evidence is a link: ' + relative)
        if path.is_file():
            with path.open('rb') as stream:
                sha = hashlib.file_digest(stream, 'sha256').hexdigest()
            records.append({'path': relative, 'bytes': path.stat().st_size, 'sha256': sha})
    return records


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['freeze', 'verify'])
    args = parser.parse_args()
    if args.mode == 'freeze':
        if BASELINE.exists():
            raise FileExistsError('Never replace the RC4 protection baseline')
        current = inventory()
        required = 'dist/candidates/MediaDock-BT-UX-Beta2-RC3-uxrc3ws1007/MediaDock.exe'
        if required not in {record['path'] for record in current['files']}:
            raise RuntimeError('Frozen RC3 GUI is missing')
        current['historical_files'] = historical_files()
        with BASELINE.open('x', encoding='utf-8') as stream:
            json.dump(current, stream, indent=2)
        print('RC4 protection frozen:', len(current['files']), 'assets,', len(current['historical_files']), 'evidence files')
        return
    old = json.loads(BASELINE.read_text(encoding='utf-8'))
    current = inventory()
    actual = {record['path']: record for record in current['files']}
    sealed = {path for path in actual if any(path.startswith(root + '/') for root in old['sealed_roots'])}
    if (sealed != {record['path'] for record in old['files']} or old['tags'] != current['tags']
            or any(actual.get(record['path']) != record for record in old['files'])):
        raise RuntimeError('Protected RC1/RC2/RC3/archive/tag identity changed')
    for record in old['historical_files']:
        path = ROOT / record['path']
        if not path.is_file() or path.is_symlink() or path.stat().st_size != record['bytes']:
            raise RuntimeError('Historical evidence member changed: ' + record['path'])
        with path.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != record['sha256']:
                raise RuntimeError('Historical evidence bytes changed: ' + record['path'])
    print('RC1/RC2/RC3/archive/tags MATCH:', len(old['files']), 'assets;', len(old['historical_files']), 'historical evidence files MATCH')


if __name__ == '__main__':
    main()
