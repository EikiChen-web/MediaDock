"""Optional local leecher for one explicitly sharing task in the isolated demo GUI."""
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import time
from uuid import uuid4

from bt_demo import ROOT, WORK, process_handle
from bt_demo_support import atomic_json, child_host, digest, listeners


def run():
    import libtorrent as lt
    sys.path.insert(0, str(ROOT / 'src'))
    from mediadock.core.bt_transfer import no_reparse, validate_files
    gui = json.loads((WORK / 'gui.json').read_text())
    host_path = no_reparse(gui['host']).resolve()
    if not host_path.is_relative_to(ROOT / '.cache/bt2a') or digest(host_path) != gui['host_sha256']:
        raise RuntimeError('Demo host identity changed')
    kernel, gui_handle, gui_creation = process_handle(gui['pid'], gui['creation'])
    host_handle = None
    session = handle = None
    work = WORK / 'leechers' / uuid4().hex
    work.mkdir(parents=True)
    receipt = {'status':'FAILED', 'gui_pid':gui['pid'], 'received_bytes':0}
    try:
        if kernel.WaitForSingleObject(gui_handle, 0) != 258:
            raise RuntimeError('Open the demo GUI and start sharing first')
        host_pid, host_creation = child_host(gui['pid'], host_path)
        _, host_handle, _ = process_handle(host_pid, host_creation)
        if host_creation < gui_creation:
            raise RuntimeError('Host is older than this GUI')
        endpoints = [p for address, p in listeners(host_pid) if address == '127.0.0.1']
        if len(endpoints) != 1:
            raise RuntimeError('Expected one loopback listener owned by the GUI host')
        data_dir = no_reparse(gui['data_dir']).resolve()
        if not data_dir.is_relative_to(WORK):
            raise RuntimeError('Only isolated demo GUI data is permitted')
        database = no_reparse(data_dir / 'mediadock.db')
        with sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=3) as connection:
            candidates = []
            for task_id, raw in connection.execute("SELECT id,raw_options_json FROM tasks WHERE status='sharing'"):
                bt = json.loads(raw).get('bt', {})
                small = [f for f in bt.get('files', []) if f['path'] == 'Demo/small.bin' and f['size'] == 1028096]
                if bt.get('network') == 'loopback' and bt.get('share') and small:
                    candidates.append((task_id, bt, small[0]))
        if len(candidates) != 1:
            raise RuntimeError('Share exactly one downloaded demo small.bin task first')
        task_id, bt, small = candidates[0]
        if not bt['priorities'][small['index']]:
            raise RuntimeError('The sharing task did not select small.bin')
        key = bt['metadata_key']
        if len(key) != 64 or any(c not in '0123456789abcdef' for c in key):
            raise ValueError('Invalid managed metadata key')
        metadata = no_reparse(data_dir / 'bt-session/metadata' / (key + '.torrent'))
        if digest(metadata) != key:
            raise ValueError('Managed metadata changed')
        info = lt.torrent_info(str(metadata))
        validate_files(bt['files'])
        fs = info.files()
        actual_files = [{'index':i, 'path':fs.file_path(i).replace('\\','/'), 'size':fs.file_size(i)}
                        for i in range(info.num_files())]
        validate_files(actual_files)
        if [(f['path'],f['size']) for f in actual_files] != [(f['path'],f['size']) for f in bt['files']]:
            raise ValueError('Sharing file map mismatch')
        h = info.info_hashes()
        identities = {**({'v1':str(h.v1)} if h.has_v1() else {}), **({'v2':str(h.v2)} if h.has_v2() else {})}
        if identities != bt['hashes'] or info.files().file_size(small['index']) != small['size']:
            raise ValueError('Sharing task metadata identity mismatch')
        settings = {'listen_interfaces':'127.0.0.1:0', 'outgoing_interfaces':'127.0.0.1',
            'enable_dht':False,'enable_lsd':False,'enable_upnp':False,'enable_natpmp':False,'dht_bootstrap_nodes':'',
            'enable_incoming_utp':False,'enable_outgoing_utp':False,'close_redundant_connections':False,
            'allow_multiple_connections_per_ip':True,
            'alert_mask':int(lt.alert.category_t.error_notification | lt.alert.category_t.storage_notification)}
        session = lt.session(settings, flags=0)
        filter_ = lt.ip_filter()
        filter_.add_rule('0.0.0.0','255.255.255.255',1)
        filter_.add_rule('::','ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff',1)
        filter_.add_rule('127.0.0.1','127.0.0.1',0)
        session.set_ip_filter(filter_)
        params = lt.add_torrent_params()
        params.ti = info
        params.save_path = str(work)
        params.trackers, params.url_seeds, params.http_seeds = [], [], []
        params.flags = (lt.torrent_flags.upload_mode | lt.torrent_flags.default_dont_download
                        | lt.torrent_flags.override_trackers | lt.torrent_flags.override_web_seeds
                        | lt.torrent_flags.apply_ip_filter)
        params.file_priorities = [0] * info.num_files()
        handle = session.add_torrent(params)
        choices = [4 if i == small['index'] else 0 for i in range(info.num_files())]
        handle.set_download_limit(65536)
        handle.prioritize_files(choices)
        connected = False
        deadline = time.monotonic() + 80
        receipt.update(task_id=task_id, host_pid=host_pid, host_creation=host_creation, peer=['127.0.0.1',endpoints[0]])
        last = 0
        while time.monotonic() < deadline:
            for alert in session.pop_alerts():
                if isinstance(alert, (lt.file_error_alert, lt.torrent_error_alert)):
                    raise RuntimeError('Leecher native error code %d' % alert.error.value())
                if isinstance(alert, lt.file_prio_alert) and not connected:
                    if list(handle.get_file_priorities()) != choices:
                        raise RuntimeError('Leecher priority confirmation mismatch')
                    handle.unset_flags(lt.torrent_flags.upload_mode)
                    handle.connect_peer(('127.0.0.1',endpoints[0]))
                    connected = True
            current = handle.status()
            receipt['received_bytes'] = current.total_payload_download
            if time.monotonic() - last > .5:
                receipt['heartbeat'] = time.monotonic()
                atomic_json(work / 'progress.json', receipt)
                last = time.monotonic()
            if kernel.WaitForSingleObject(gui_handle,0) != 258 or kernel.WaitForSingleObject(host_handle,0) != 258:
                raise RuntimeError('The owning GUI/host exited')
            if current.is_finished and current.total_wanted_done == small['size']:
                actual = digest(work / 'Demo/small.bin')
                expected = hashlib.sha256(bytes(range(251)) * 4096).hexdigest()
                if actual != expected:
                    raise RuntimeError('Received demo content hash mismatch')
                receipt.update(status='PASS', sha256=actual)
                break
            time.sleep(.05)
        else:
            raise TimeoutError('Demo leecher deadline; the GUI may have stopped sharing')
    except BaseException as error:
        receipt['error'] = type(error).__name__ + ': ' + str(error)
        raise
    finally:
        if handle is not None:
            handle.pause()
        if session is not None:
            session.pause()
        handle = session = None
        if host_handle is not None:
            kernel.CloseHandle(host_handle)
        kernel.CloseHandle(gui_handle)
        atomic_json(work / 'result.json', receipt)
    print(json.dumps(receipt), flush=True)
