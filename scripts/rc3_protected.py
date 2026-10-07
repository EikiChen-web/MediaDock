"""Freeze and compare existing releases, including RC2, without changing them."""
import argparse
import json
from verify_btux_protected import ROOT, inventory


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['freeze', 'verify'])
    args = parser.parse_args()
    baseline = ROOT / '.cache/btux/rc3-protected-baseline.json'
    if args.mode == 'freeze' and baseline.exists():
        raise FileExistsError('Never replace the RC3 protection baseline')
    current = inventory()
    if args.mode == 'freeze':
        required = 'dist/candidates/MediaDock-BT-UX-Beta2-RC2-uxrc2ia1007/MediaDock.exe'
        if required not in {r['path'] for r in current['files']}:
            raise RuntimeError('Frozen RC2 GUI is missing')
        with baseline.open('x', encoding='utf-8') as stream:
            json.dump(current, stream, indent=2)
        print('RC3 protection baseline:', len(current['files']), 'files')
    else:
        old = json.loads(baseline.read_text(encoding='utf-8'))
        actual = {r['path']: r for r in current['files']}
        sealed = {p for p in actual if any(p.startswith(root + '/') for root in old['sealed_roots'])}
        if (sealed != {r['path'] for r in old['files']} or old['tags'] != current['tags']
                or any(actual.get(r['path']) != r for r in old['files'])):
            raise RuntimeError('Protected RC1/RC2/archive/tag identity changed')
        print('RC1/RC2/archive/tags MATCH:', len(old['files']), 'files')


if __name__ == '__main__':
    main()
