"""Supplement notices without altering the frozen 38-member candidate."""
import hashlib
import json
from pathlib import Path
import shutil
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT / '.cache/btux/rc8-installer1009a/licenses2'
SOURCES = {
    'GPL-3.0.txt': 'https://raw.githubusercontent.com/qt/qtbase/v6.11.1/LICENSES/GPL-3.0-only.txt',
    'LGPL-3.0.txt': 'https://raw.githubusercontent.com/qt/qtbase/v6.11.1/LICENSES/LGPL-3.0-only.txt',
    'deno-v2.9.5-LICENSE.md': 'https://raw.githubusercontent.com/denoland/deno/v2.9.5/LICENSE.md',
    'yt-dlp-2026.08.19-LICENSE.txt': 'https://raw.githubusercontent.com/yt-dlp/yt-dlp/2026.08.19/LICENSE',
    'yt-dlp-2026.08.19-README.md': 'https://raw.githubusercontent.com/yt-dlp/yt-dlp/2026.08.19/README.md',
}

def main():
    TARGET.mkdir()
    provenance = []
    for name, url in SOURCES.items():
        with urllib.request.urlopen(url, timeout=30) as response:
            body = response.read(2_000_001)
            if response.status != 200 or len(body) > 2_000_000 or b'<html' in body.lower()[:1000]:
                raise ValueError('Invalid license response: ' + name)
        body.decode('utf-8')
        (TARGET / name).write_bytes(body)
        provenance.append({'file': name, 'source': url, 'bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest()})
    originals = [('LICENSE', 'MediaDock-LICENSE.txt'), ('.runtime/python/LICENSE.txt', 'Python-runtime-notices.txt')]
    for dist in sorted((ROOT / '.venv/Lib/site-packages').glob('*.dist-info')):
        for filename in ('licenses', 'LICENSE', 'LICENSE.txt', 'NOTICE'):
            found = dist / filename
            paths = sorted(p for p in found.rglob('*') if p.is_file()) if found.is_dir() else ([found] if found.is_file() else [])
            for path in paths:
                originals.append((str(path.relative_to(ROOT)), 'build-environment/' + dist.name + '/' + str(path.relative_to(dist)).replace('\\', '/')))
    for source, name in originals:
        path = TARGET / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / source, path)
        provenance.append({'file': name, 'source': 'frozen-build-local:' + source, 'bytes': path.stat().st_size,
                           'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
    (TARGET / 'license-provenance.json').write_text(json.dumps(provenance, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'status': 'TEXTS_COLLECTED_NOT_LEGAL_CERTIFICATION', 'files': len(provenance)}))

if __name__ == '__main__':
    main()
