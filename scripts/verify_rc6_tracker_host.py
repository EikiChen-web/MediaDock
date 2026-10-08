"""Packaged Host original preview/retry proof; never enqueue original content."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts')]
from mediadock.core.bt_errors import BtRemoteError
from mediadock.core.bt_network import default_profile
from mediadock.services.bt_process import BtProcess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', required=True)
    parser.add_argument('--host-sha256', required=True)
    parser.add_argument('--input', required=True)
    parser.add_argument('--id', required=True)
    args = parser.parse_args()
    if not args.id.isalnum(): raise ValueError('Fresh alphanumeric ID required')
    host = Path(args.host).resolve(strict=True)
    assert hashlib.sha256(host.read_bytes()).hexdigest() == args.host_sha256
    spec = json.loads(Path(args.input).read_text(encoding='utf-8'))
    original = Path(spec['torrent']); blob = original.read_bytes()
    assert hashlib.sha256(blob).hexdigest() == spec['sha256']
    work = ROOT / '.cache/btux' / args.id; work.mkdir()
    checks = []
    owner = BtProcess([str(host)], work / 'host', component_directory=host.parent)
    status = 'FAIL'
    try:
        hello = owner.request('hello')
        assert hello['version'] == '2.1.1.0' and hello['protocol'] == 3
        for url, expected in [('wss://unsupported.example/a', 'unsupported_tracker'),
                              ('http://x.example:0/a', 'invalid_tracker'),
                              ('https://external.example/a', 'profile_tracker_unavailable')]:
            try:
                owner.request('preview', 'bad', 1, {'network': 'loopback', 'profile': default_profile(),
                    'magnet': 'magnet:?xt=urn:btih:' + '1'*40 + '&tr=' + url})
            except BtRemoteError as error:
                assert error.code == expected
            else: raise AssertionError('Invalid source accepted')
            assert owner.request('hello')['pid'] == hello['pid']
            assert not owner.request('inspect', 'bad', 1)['present']
            checks.append({'validation_code': expected, 'same_host_pid': True, 'partial_task': False})
        for attempt in (1, 2):
            task = 'abc' + str(attempt)
            owner.request('preview', task, attempt, {'network': 'loopback', 'profile': default_profile(), 'path': str(original)})
            deadline = time.monotonic() + 25
            snapshot = None
            while time.monotonic() < deadline:
                snapshot = owner.request('status', task, attempt)
                if snapshot['metadata']: break
                if snapshot.get('error'): raise RuntimeError('Original preview rejected; see classified GUI error')
                time.sleep(.1)
            else:
                # Native frames contain original credential-bearing URLs.
                raise TimeoutError('Original metadata preview deadline exceeded')
            metadata = snapshot['metadata']
            assert len(metadata['files']) == 47 and metadata['hashes'] == {'v1': '9afb63ff7b49ec4090da0bfb9f1b34af8250994a'}
            tree_sha = hashlib.sha256(json.dumps(metadata['files'], sort_keys=True).encode()).hexdigest()
            assert tree_sha == 'fa911fda2e8fe8132e94e020f70d7258591b280b75e7af2ab546c8cc7bd1a8d3'
            assert len(metadata['tracker_config']['original']) == 163
            assert metadata['tracker_diagnostics']['supported_tracker'] == 0
            assert snapshot['payload'] == snapshot['payload_upload'] == snapshot['peers'] == 0
            assert snapshot['network_status']['dht_nodes'] == 0
            assert (owner.root / 'metadata' / (spec['sha256'] + '.torrent')).read_bytes() == blob
            owner.stop_converged(task, attempt)
            assert not owner.request('inspect', task, attempt)['present']
            checks.append({'original_preview_attempt': attempt, 'files': 47, 'file_tree_sha256': tree_sha, 'payload': 0, 'peers': 0, 'dht_nodes': 0})
        assert owner.request('hello')['pid'] == hello['pid']
        assert original.read_bytes() == blob
        assert not any(path.is_file() for path in (owner.root / 'preview').rglob('*'))
        owner.close()
        assert owner.exit_reason == 'normal_close' and owner.diagnostics()['exit_code'] == 0
        status = 'PASS'
    finally:
        owner.close()
        (work / 'result.json').write_text(json.dumps({'status': status, 'lane': 'PACKAGED_HOST_PREVIEW_ONLY_LOOPBACK',
            'host_sha256': args.host_sha256, 'original_sha256': spec['sha256'], 'checks': checks,
            'host': owner.diagnostics(), 'original_content_download': 'NOT_EXECUTED'}, indent=2), encoding='utf-8')
    print(json.dumps({'status': status, 'checks': checks}))


if __name__ == '__main__': main()
