"""Fixed 2.1.1 Windows long-path and session-limit proof, owned Loopback data."""
import argparse
import gc
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from mediadock.core.bt_network import default_profile, session_settings


def long_path(path):
    return Path('\\\\?\\' + str(path.absolute())) if os.name == 'nt' else path


def until(reader, check, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = reader()
        if check(value): return value
        time.sleep(.05)
    raise TimeoutError('Owned native state did not converge')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--id', required=True)
    args = parser.parse_args()
    if not re.fullmatch('[a-z0-9]{4,20}', args.id): raise ValueError('Fresh bounded ID required')
    import libtorrent as lt
    module = Path(lt.__file__).resolve(strict=True)
    assert module == (ROOT / '.cache/bt2a/venv/Lib/site-packages/libtorrent/__init__.cp312-win_amd64.pyd').resolve(strict=True)
    native_sha = hashlib.sha256(module.read_bytes()).hexdigest()
    assert native_sha == '8eed45e1e99cac609f84d04539754daef97ea6963e4f8f38aa41b437f379a293' and lt.__version__ == '2.1.1.0'
    work = ROOT / '.cache/bt2a' / args.id
    work.mkdir()
    seed = work / ('owned-source-' + 'a' * 48)
    destination = work / ('owned-destination-' + 'b' * 48)
    relative = 'Owned/' + 'x' * 90 + '/' + 'y' * 89 + '.bin'
    assert len(relative) <= 220
    source = seed / relative
    target = destination / relative
    assert len(str(target)) > 260
    content = bytes(range(251)) * 16711
    sessions, handles, samples = [], [], []
    seeder = downloader = receiver = owner = None
    seed_handle = down_handle = receiver_handle = handle = None
    result = {'status': 'RUNNING', 'lane': 'FIXED_NATIVE_API_OWNED_LOOPBACK',
              'native_version': lt.__version__, 'native_sha256': native_sha,
              'public_network': 'NOT_EXECUTED', 'original_file': 'NOT_READ',
              'target_absolute_chars': len(str(target)), 'relative_chars': len(relative)}
    try:
        seed.mkdir(); destination.mkdir()
        long_path(source.parent).mkdir(parents=True)
        long_path(source).write_bytes(content)
        fs = lt.file_storage()
        fs.add_file(relative, len(content))
        creator = lt.create_torrent(fs, 16384, lt.create_torrent.v1_only)
        lt.set_piece_hashes(creator, str(seed))
        blob = lt.bencode(creator.generate())
        info = lt.torrent_info(blob)
        def session():
            settings = session_settings(default_profile())
            settings['listen_interfaces'] = '127.0.0.1:0'
            value = lt.session(settings, flags=0)
            sessions.append(value)
            allowed = lt.ip_filter()
            allowed.add_rule('0.0.0.0', '255.255.255.255', 1)
            allowed.add_rule('127.0.0.1', '127.0.0.1', 0)
            allowed.add_rule('::', 'ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff', 1)
            value.set_ip_filter(allowed)
            return value
        seeder, downloader = session(), session()
        global_id = downloader.global_peer_class_id
        local_id = downloader.local_peer_class_id
        assignments = lt.ip_filter()
        assignments.add_rule('0.0.0.0', '255.255.255.255', 1 << global_id)
        assignments.add_rule('::', 'ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff', 1 << global_id)
        downloader.set_peer_class_filter(assignments)
        rate = 32768
        downloader.apply_settings({'download_rate_limit': rate, 'upload_rate_limit': rate})
        actual = downloader.get_settings()
        assert actual['download_rate_limit'] == actual['upload_rate_limit'] == rate
        # This fixed Python binding exposes the setter, but not the C++ getter.
        # Inspect the submitted filter and verify its effect with payload below.
        assert assignments.access('127.0.0.1') == 1 << global_id
        result.update(global_peer_class_id=global_id, local_peer_class_id=local_id,
                      local_peer_assigned_to_global=True, rate_bytes_per_second=rate)
        def add(owner, parent):
            params = lt.add_torrent_params()
            params.ti = info; params.save_path = str(parent)
            params.flags &= ~(lt.torrent_flags.paused | lt.torrent_flags.auto_managed)
            params.flags |= lt.torrent_flags.override_trackers
            params.trackers = []; params.dht_nodes = []
            handle = owner.add_torrent(params)
            handles.append((owner, handle))
            return handle
        seed_handle = add(seeder, seed)
        until(seed_handle.status, lambda value: value.is_seeding)
        port = until(seeder.listen_port, lambda value: value != 0)
        down_handle = add(downloader, destination)
        down_handle.connect_peer(('127.0.0.1', port))
        until(down_handle.status, lambda value: value.total_payload_download > 0)
        started = time.monotonic()
        initial = down_handle.status().total_payload_download
        while time.monotonic() - started < 8:
            status = down_handle.status()
            assert not status.errc.value()
            samples.append({'seconds': round(time.monotonic() - started, 3), 'payload': status.total_payload_download})
            time.sleep(.2)
        elapsed = time.monotonic() - started
        final = down_handle.status().total_payload_download
        average = (final - initial) / elapsed
        assert 0 < average < rate * 1.6 and not down_handle.status().is_seeding
        result.update(measured_download_rate=average, limited_window_seconds=elapsed,
                      limited_payload_growth=final-initial, samples=samples)
        downloader.apply_settings({'download_rate_limit': 0, 'upload_rate_limit': 0})
        until(down_handle.status, lambda value: value.is_seeding, seconds=45)
        down_handle.flush_cache()
        until(lambda: long_path(target).read_bytes(), lambda value: value == content)
        receiver_dir = work / ('owned-receiver-' + 'c' * 48)
        receiver_dir.mkdir()
        receiver = session()
        downloader.apply_settings({'upload_rate_limit': rate})
        receiver_handle = add(receiver, receiver_dir)
        receiver_handle.connect_peer(('127.0.0.1', until(downloader.listen_port, lambda value: value != 0)))
        until(receiver_handle.status, lambda value: value.total_payload_download > 0)
        upload_started = time.monotonic()
        upload_initial = down_handle.status().total_payload_upload
        while time.monotonic() - upload_started < 8:
            assert not receiver_handle.status().errc.value()
            time.sleep(.2)
        upload_elapsed = time.monotonic() - upload_started
        upload_growth = down_handle.status().total_payload_upload - upload_initial
        upload_average = upload_growth / upload_elapsed
        assert 0 < upload_average < rate * 1.6 and not receiver_handle.status().is_seeding
        downloader.apply_settings({'upload_rate_limit': 0})
        until(receiver_handle.status, lambda value: value.is_seeding, seconds=45)
        receiver_handle.flush_cache()
        until(lambda: long_path(receiver_dir / relative).read_bytes(), lambda value: value == content)
        result.update(status='PASS', full_content_sha256=hashlib.sha256(content).hexdigest(),
                      native_long_path_transfer=True, zero_means_unlimited=True,
                      measured_upload_rate=upload_average, upload_window_seconds=upload_elapsed,
                      limited_upload_growth=upload_growth)
    except BaseException as error:
        result.update(status='FAIL', error_type=type(error).__name__,
                      error_line=traceback.extract_tb(error.__traceback__)[-1].lineno)
    finally:
        cleanup_errors = []
        for owner, handle in handles:
            try:
                owner.remove_torrent(handle)
            except BaseException as error:
                cleanup_errors.append({'stage': 'remove', 'error_type': type(error).__name__})
        for owner in sessions:
            try:
                until(owner.get_torrents, lambda values: not values, seconds=10)
                owner.pause()
            except BaseException as error:
                cleanup_errors.append({'stage': 'converge', 'error_type': type(error).__name__})
        handles.clear()
        seed_handle = down_handle = receiver_handle = handle = None
        sessions.clear()
        seeder = downloader = receiver = owner = None
        gc.collect()
        result['cleanup_errors'] = cleanup_errors
        result['native_sessions_released'] = not cleanup_errors
        if cleanup_errors: result['status'] = 'FAIL'
        (work / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))
    if result['status'] != 'PASS': raise SystemExit(1)


if __name__ == '__main__': main()
