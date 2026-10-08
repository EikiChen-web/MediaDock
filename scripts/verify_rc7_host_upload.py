"""Packaged Host upload cap, using only self-owned loopback content."""
import argparse
import gc
import hashlib
import json
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts')]
from mediadock.core.bt_network import default_profile, session_settings
from mediadock.core.bt_transfer import make_bt_task
from mediadock.services.bt_process import BtProcess
from verify_bt_prototype import wait


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', required=True)
    parser.add_argument('--host-sha256', required=True)
    parser.add_argument('--id', required=True)
    args = parser.parse_args()
    assert re.fullmatch(r'[a-z0-9]{4,20}', args.id)
    host = Path(args.host).resolve(strict=True)
    assert hashlib.sha256(host.read_bytes()).hexdigest() == args.host_sha256
    import libtorrent as lt
    assert lt.__version__ == '2.1.1.0'
    work = ROOT / '.cache/bt2a' / args.id
    work.mkdir()
    result = {'status': 'RUNNING', 'lane': 'PACKAGED_HOST_WITH_NATIVE_LOOPBACK_RECEIVER',
              'NETWORK_FIELD_VALIDATION': 'PARTIAL'}
    owner = receiver = handle = None
    entries = []
    try:
        seed, receiver_root = work / 'seed', work / 'receiver'
        seed.mkdir(); receiver_root.mkdir()
        body = hashlib.sha256(b'RC7 owned upload only').digest() * (128 * 1024)
        relative = 'Owned-Upload.bin'
        (seed / relative).write_bytes(body)
        storage = lt.file_storage(); storage.add_file(relative, len(body))
        creator = lt.create_torrent(storage, 16384, lt.create_torrent.v1_only)
        lt.set_piece_hashes(creator, str(seed))
        original = creator.generate()
        original[b'nodes'] = [[b'198.51.100.7', 6881]]
        blob = lt.bencode(original)
        torrent = work / 'owned.torrent'; torrent.write_bytes(blob)
        result['original_metainfo_sha256'] = hashlib.sha256(blob).hexdigest()
        owner = BtProcess([str(host)], work / 'host', component_directory=host.parent)
        assert owner.request('hello')['protocol'] == 3
        ack = owner.request('limits', data={'revision': 1, 'download': 0, 'upload': 32768})
        assert ack['upload'] == 32768 and not ack['applied']
        entries.append(('abc', 1))
        owner.request('preview', 'abc', 1, {'network': 'loopback', 'profile': default_profile(), 'path': str(torrent)})
        preview, _ = wait(owner, 'abc', 1, lambda value: bool(value['metadata']))
        assert preview['payload'] == preview['payload_upload'] == 0
        assert preview['network_status']['dht_nodes'] == 0
        owner.stop_converged('abc', 1); entries.clear()
        metadata = preview['metadata']
        settings = session_settings(default_profile())
        settings['listen_interfaces'] = '127.0.0.1:0'
        receiver = lt.session(settings, flags=0)
        allowed = lt.ip_filter()
        allowed.add_rule('0.0.0.0', '255.255.255.255', 1)
        allowed.add_rule('127.0.0.1', '127.0.0.1', 0)
        allowed.add_rule('::', 'ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff', 1)
        receiver.set_ip_filter(allowed)
        native_view = dict(original); native_view.pop(b'nodes')
        params = lt.add_torrent_params(); params.ti = lt.torrent_info(lt.bencode(native_view))
        params.save_path = str(receiver_root); params.trackers = []; params.dht_nodes = []
        params.flags &= ~(lt.torrent_flags.paused | lt.torrent_flags.auto_managed)
        params.flags |= lt.torrent_flags.override_trackers
        handle = receiver.add_torrent(params)
        deadline = time.monotonic() + 10
        while not receiver.is_listening():
            receiver.pop_alerts()
            if time.monotonic() > deadline: raise TimeoutError('Owned receiver listen deadline')
            time.sleep(.05)
        metadata['peers'] = [['127.0.0.1', receiver.listen_port()]]
        task = make_bt_task(metadata, str(work), [4], 'loopback')
        transfer = task['raw_options']['bt']; transfer['share'] = True
        (Path(transfer['root']) / relative).write_bytes(body)
        entries.append((task['id'], 1))
        owner.add_converged('add', task['id'], 1, {'network': 'loopback', 'bt': transfer})
        before, _ = wait(owner, task['id'], 1, lambda value: value['payload_upload'] >= 32768, timeout=50)
        assert before['full_seed'] and before['network_status']['dht_nodes'] == 0
        started = time.monotonic(); initial = before['payload_upload']
        samples = []
        while time.monotonic() - started < 10:
            snapshot = owner.request('status', task['id'], 1)
            if snapshot['error']: raise RuntimeError('Packaged Host reported an upload error')
            samples.append({'at': time.monotonic(), 'payload_upload': snapshot['payload_upload']})
            receiver.pop_alerts(); time.sleep(.2)
        elapsed = time.monotonic() - started
        final = owner.request('status', task['id'], 1)
        rate = (final['payload_upload'] - initial) / elapsed
        assert 8192 < rate < 49152 and not handle.status().is_seeding
        zero_started = time.monotonic(); zero_initial = final['payload_upload']
        ack = owner.request('limits', data={'revision': 2, 'download': 0, 'upload': 0})
        assert ack['applied'] and ack['scope'] == 'session_including_local_peers' and ack['download'] == ack['upload'] == 0
        deadline = time.monotonic() + 45
        while not handle.status().is_seeding:
            receiver.pop_alerts()
            if time.monotonic() > deadline: raise TimeoutError('Unlimited upload completion deadline')
            time.sleep(.05)
        zero_elapsed = time.monotonic() - zero_started
        zero_final = owner.request('status', task['id'], 1)
        zero_rate = (zero_final['payload_upload'] - zero_initial) / zero_elapsed
        assert zero_rate > 65536, 'Upload zero did not exceed the previous session limit'
        handle.flush_cache()
        deadline = time.monotonic() + 10
        while (receiver_root / relative).read_bytes() != body:
            receiver.pop_alerts()
            if time.monotonic() > deadline: raise TimeoutError('Receiver cache flush deadline')
            time.sleep(.1)
        assert torrent.read_bytes() == blob
        result.update(status='CHECKS_PASS_PENDING_CLEANUP', measured_upload_bps=rate, rate_window_seconds=elapsed,
                      configured_upload_bps=32768, zero_unlimited_live_ack=ack,
                      measured_zero_upload_bps=zero_rate, zero_window_seconds=zero_elapsed,
                      local_peer_limit_effective=True, samples=samples,
                      content_sha256=hashlib.sha256(body).hexdigest(), nodes_isolated=True)
    except BaseException as error:
        result.update(status='FAIL', error_type=type(error).__name__, error=str(error))
        raise
    finally:
        cleanup_errors = []
        if owner:
            for identity, attempt in entries:
                try: owner.stop_converged(identity, attempt)
                except Exception as error: cleanup_errors.append(type(error).__name__)
            try: owner.close()
            except Exception as error: cleanup_errors.append(type(error).__name__)
            result['host_cleanup'] = owner.diagnostics()
            if result['host_cleanup']['exit_code'] != 0 or result['host_cleanup']['exit_reason'] != 'normal_close':
                cleanup_errors.append('Host_abnormal_shutdown')
        if receiver:
            try:
                if handle is not None: receiver.remove_torrent(handle)
                deadline = time.monotonic() + 10
                while receiver.get_torrents():
                    receiver.pop_alerts()
                    if time.monotonic() > deadline: raise TimeoutError('Receiver remove deadline')
                    time.sleep(.05)
                receiver.pause()
            except Exception as error: cleanup_errors.append(type(error).__name__)
        handle = receiver = None; gc.collect()
        result['cleanup_errors'] = cleanup_errors
        result['status'] = 'PASS' if result['status'] == 'CHECKS_PASS_PENDING_CLEANUP' and not cleanup_errors else 'FAIL'
        (work / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({'status': result['status'], 'evidence': str(work / 'result.json')}))
    if result['status'] != 'PASS': raise SystemExit(1)


if __name__ == '__main__': main()
