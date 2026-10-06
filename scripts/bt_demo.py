"""Reusable generated loopback demo; its seeder outlives the GUI until stop."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler
from bt_demo_support import atomic_bytes, atomic_json, digest, listeners, run_child

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".cache/bt2a/demo"


def process_handle(pid, expected=None):
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4)]
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetExitCodeProcess.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x100000 | 0x1000, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    times = [wintypes.FILETIME() for _ in range(4)]
    if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
        kernel.CloseHandle(handle)
        raise ctypes.WinError(ctypes.get_last_error())
    creation = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    if expected is not None and creation != expected:
        kernel.CloseHandle(handle)
        raise RuntimeError("Seeder PID identity changed; no control action performed")
    return kernel, handle, creation


def save(value):
    atomic_json(WORK / "status.json", value)


def status():
    try:
        return json.loads((WORK / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def demo_magnet(lt, info, peer_port, token):
    fields = [(k, v) for k, v in parse_qsl(urlsplit(lt.make_magnet_uri(info)).query) if k != 'dn']
    return 'magnet:?' + urlencode([*fields, ('dn', 'Demo-' + token), ('x.pe', f'127.0.0.1:{peer_port}')])


def check_tracker(lt, info, peer_port, tracker_port):
    import socket
    query = urlencode({'info_hash': info.info_hashes().v1.to_bytes(), 'peer_id': b'-MDTEST-1234567890123',
                       'port': 1, 'uploaded': 0, 'downloaded': 0, 'left': 1, 'compact': 1})
    with build_opener(ProxyHandler({})).open(f'http://127.0.0.1:{tracker_port}/announce?{query}', timeout=3) as reply:
        peers = lt.bdecode(reply.read(65536))[b'peers']
    if peers != socket.inet_aton('127.0.0.1') + peer_port.to_bytes(2, 'big'):
        raise RuntimeError('Tracker did not return the current demo seed')


def check_ready(nonce):
    import libtorrent as lt
    import socket
    value = status()
    endpoints = json.loads((WORK / 'endpoints.json').read_text())
    if (value.get('state') != 'running' or value.get('protocol') != 2 or not value.get('ready')
            or value.get('ready_nonce') != nonce or time.time() - value.get('heartbeat', 0) > 5):
        raise RuntimeError('Seeder READY receipt missing or stale')
    for key in ('generation', 'pid', 'creation', 'hashes', 'magnet_sha256', 'torrent_sha256', 'peer', 'tracker'):
        if value[key] != endpoints[key]:
            raise RuntimeError('Demo endpoint/session identity mismatch')
    kernel, process, _ = process_handle(value['pid'], value['creation'])
    try:
        if kernel.WaitForSingleObject(process, 0) != 258:
            raise RuntimeError('Seeder exited')
        actual = listeners(value['pid'])
        if any(('127.0.0.1', value[k]) not in actual for k in ('peer', 'tracker')):
            raise RuntimeError('Seeder does not own the advertised listeners')
        info = lt.torrent_info(str(WORK / 'MediaDock-local-demo.torrent'))
        hashes = info.info_hashes()
        if value['hashes'] != {'v1': str(hashes.v1), 'v2': str(hashes.v2)} or info.priv():
            raise RuntimeError('Demo torrent identity/metadata extension mismatch')
        magnet = demo_magnet(lt, info, value['peer'], value['generation'])
        if (WORK / 'magnet.txt').read_text() != magnet or value['magnet'] != magnet:
            raise RuntimeError('Stale demo magnet')
        if digest(WORK / 'magnet.txt') != value['magnet_sha256'] or digest(WORK / 'MediaDock-local-demo.torrent') != value['torrent_sha256']:
            raise RuntimeError('Demo generated file digest mismatch')
        expected = {'Demo/large.bin': hashlib.sha256(bytes(range(256)) * 131072).hexdigest(),
                    'Demo/small.bin': hashlib.sha256(bytes(range(251)) * 4096).hexdigest()}
        if value['sha256'] != expected or any(digest(WORK / 'seed' / name) != h for name, h in expected.items()):
            raise RuntimeError('Demo seed content mismatch')
        with socket.create_connection(('127.0.0.1', value['peer']), timeout=2):
            pass
        check_tracker(lt, info, value['peer'], value['tracker'])
        if status().get('generation') != value['generation'] or kernel.WaitForSingleObject(process, 0) != 258:
            raise RuntimeError('Seeder generation changed during verification')
        return value
    finally:
        kernel.CloseHandle(process)


def record_gui(host):
    kernel, process, creation = process_handle(os.getpid())
    kernel.CloseHandle(process)
    record = {'event': 'gui_started', 'pid': os.getpid(), 'creation': creation,
              'host': str(Path(host).resolve()), 'host_sha256': digest(Path(host)),
              'data_dir': str(Path(os.environ['MEDIADOCK_DATA_DIR']).resolve())}
    if not Path(record['data_dir']).is_relative_to(WORK):
        raise ValueError('Demo GUI must use isolated demo data')
    atomic_json(WORK / 'gui.json', record)
    print(json.dumps(record), flush=True)


def serve(token):
    import msvcrt
    import socket
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import libtorrent as lt
    assert lt.__version__ == "2.1.1.0"
    kernel, identity_handle, creation = process_handle(os.getpid())
    kernel.CloseHandle(identity_handle)
    with (WORK / "seeder.lock").open("a+b") as lock:
        lock.seek(0)
        lock.write(b"0")
        lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        seed = WORK / "seed"
        seed.mkdir(exist_ok=True)
        (seed / "Demo").mkdir(exist_ok=True)
        content = {"Demo/large.bin": bytes(range(256)) * 131072,
                   "Demo/small.bin": bytes(range(251)) * 4096}
        for name, data in content.items():
            path = seed / name
            if path.exists():
                if hashlib.sha256(path.read_bytes()).digest() != hashlib.sha256(data).digest():
                    raise RuntimeError("Existing generated seed content changed")
            else:
                path.write_bytes(data)
        endpoint_file = WORK / "endpoints.json"
        endpoints = json.loads(endpoint_file.read_text()) if endpoint_file.exists() else {}
        session = lt.session({"listen_interfaces": "127.0.0.1:" + str(endpoints.get("peer", 0)), "outgoing_interfaces": "127.0.0.1",
            "enable_dht": False, "enable_lsd": False, "enable_upnp": False, "enable_natpmp": False,
            "dht_bootstrap_nodes": "", "enable_incoming_utp": False, "enable_outgoing_utp": False,
            "allow_multiple_connections_per_ip": True, "close_redundant_connections": False,
            "alert_mask": int(lt.alert.category_t.error_notification)}, flags=0)
        session.add_extension("ut_metadata")
        ip_filter = lt.ip_filter()
        ip_filter.add_rule("0.0.0.0", "255.255.255.255", 1)
        ip_filter.add_rule("::", "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff", 1)
        ip_filter.add_rule("127.0.0.1", "127.0.0.1", 0)
        session.set_ip_filter(ip_filter)
        deadline = time.monotonic() + 10
        while not session.is_listening():
            if time.monotonic() > deadline:
                raise TimeoutError("Seeder listen deadline")
            time.sleep(.05)
        peer_port = session.listen_port()
        if endpoints and peer_port != endpoints["peer"]:
            raise RuntimeError("Saved demo peer port unavailable; existing task sources preserved")
        class Tracker(BaseHTTPRequestHandler):
            def do_GET(self):
                if not self.path.startswith("/announce?"):
                    self.send_error(404)
                    return
                body = lt.bencode({b"interval": 5, b"complete": 1, b"incomplete": 0,
                    b"peers": socket.inet_aton("127.0.0.1") + peer_port.to_bytes(2, "big")})
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *args):
                pass
        tracker = ThreadingHTTPServer(("127.0.0.1", endpoints.get("tracker", 0)), Tracker)
        tracker.daemon_threads = True
        worker = threading.Thread(target=tracker.serve_forever, daemon=True)
        worker.start()
        handle = None
        try:
            if not endpoints:
                endpoint_file.write_text(json.dumps({"peer": peer_port, "tracker": tracker.server_port}), encoding="utf-8")
            fs = lt.file_storage()
            for name, data in content.items():
                fs.add_file(name, len(data))
            creator = lt.create_torrent(fs, 16384)
            # Private torrents disable ut_metadata in the pinned native library.
            # Discovery is instead restricted by loopback binding/filter and disabled DHT/PEX/LSD.
            creator.add_tracker(f"http://127.0.0.1:{tracker.server_port}/announce")
            lt.set_piece_hashes(creator, str(seed))
            blob = lt.bencode(creator.generate())
            atomic_bytes(WORK / "MediaDock-local-demo.torrent", blob)
            info = lt.torrent_info(blob)
            params = lt.add_torrent_params()
            params.ti = info
            params.save_path = str(seed)
            params.trackers = []
            params.flags &= ~(lt.torrent_flags.auto_managed | lt.torrent_flags.paused)
            params.flags |= lt.torrent_flags.override_trackers
            handle = session.add_torrent(params)
            deadline = time.monotonic() + 20
            while not handle.status().is_seeding:
                session.pop_alerts()
                if time.monotonic() > deadline:
                    raise TimeoutError("Seeder check deadline")
                time.sleep(.05)
            def publish(nonce):
                current = handle.status()
                if not current.has_metadata or not current.is_seeding or info.priv():
                    raise RuntimeError('Demo seed metadata/content is not ready')
                if session.listen_port() != peer_port or not session.is_listening():
                    raise RuntimeError('Demo peer listener changed')
                sums = {name: hashlib.sha256(data).hexdigest() for name, data in content.items()}
                if any(digest(seed / name) != h for name, h in sums.items()):
                    raise RuntimeError('Generated demo content changed')
                check_tracker(lt, info, peer_port, tracker.server_port)
                with socket.create_connection(('127.0.0.1', peer_port), timeout=2):
                    pass
                magnet = demo_magnet(lt, info, peer_port, token)
                atomic_bytes(WORK / 'MediaDock-local-demo.torrent', blob)
                atomic_bytes(WORK / 'magnet.txt', magnet.encode('utf-8'))
                value = {'state':'running', 'protocol':2, 'ready':True, 'ready_nonce':nonce,
                    'generation':token, 'token':token, 'pid':os.getpid(), 'creation':creation, 'version':lt.__version__,
                    'peer':peer_port, 'tracker':tracker.server_port,
                    'hashes': {'v1':str(info.info_hashes().v1), 'v2':str(info.info_hashes().v2)},
                    'metadata_extension':True, 'seeder_metadata':True, 'sha256':sums,
                    'torrent':str(WORK / 'MediaDock-local-demo.torrent'), 'magnet':magnet,
                    'magnet_sha256':digest(WORK / 'magnet.txt'), 'torrent_sha256':hashlib.sha256(blob).hexdigest()}
                atomic_json(endpoint_file, {key:value[key] for key in
                    ('generation','pid','creation','hashes','magnet_sha256','torrent_sha256','peer','tracker')})
                return value
            record = publish(token)
            while True:
                session.pop_alerts()
                try:
                    refresh = json.loads((WORK / 'refresh.json').read_text())
                except (OSError, ValueError):
                    refresh = {}
                if refresh.get('token') == token and refresh.get('nonce') != record['ready_nonce']:
                    record = publish(refresh['nonce'])
                stop = WORK / "stop.json"
                try:
                    if json.loads(stop.read_text()).get("token") == token:
                        break
                except (OSError, ValueError, AttributeError):
                    pass
                save({**record, "heartbeat": time.time()})
                time.sleep(.25)
        finally:
            if handle is not None:
                handle.pause()
            session.pause()
            tracker.shutdown()
            tracker.server_close()
            worker.join(timeout=3)
            del handle
            del session
            save({"state": "stopped", "token": token, "pid": os.getpid(), "creation": creation})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["start", "serve", "stop", "gui", "smoke", "verify", "leecher", "leecher-worker"])
    parser.add_argument("--token", default="")
    parser.add_argument("--host", default="")
    parser.add_argument("--reuse-only", action="store_true")
    args = parser.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    if args.mode == 'verify':
        print(json.dumps({'status':'READY', **check_ready(args.token)}), flush=True)
        return
    if args.mode in {'leecher', 'leecher-worker'}:
        if args.mode == 'leecher':
            command = [str(ROOT / '.cache/bt2a/venv/Scripts/python.exe'), '-B', str(Path(__file__)), 'leecher-worker']
            raise SystemExit(run_child(command, ROOT, 100))
        from bt_demo_leecher import run
        run()
        return
    if args.mode == "serve":
        serve(args.token)
        return
    if args.mode == "start":
        old = status()
        if old.get("state") == "running" and time.time() - old.get("heartbeat", 0) < 5:
            if old.get('protocol') != 2:
                raise RuntimeError('Stop the previous demo seeder before starting the revised demo')
            kernel, process, _ = process_handle(old['pid'], old['creation'])
            try:
                if kernel.WaitForSingleObject(process, 0) != 258:
                    raise RuntimeError('Seeder identity is no longer live')
            finally:
                kernel.CloseHandle(process)
            nonce = uuid4().hex
            atomic_json(WORK / 'refresh.json', {'token':old['token'], 'nonce':nonce})
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                current = status()
                if current.get('token') == old['token'] and current.get('ready_nonce') == nonce:
                    break
                time.sleep(.1)
            else:
                raise TimeoutError('Seeder refresh deadline')
            command = [str(ROOT / '.cache/bt2a/venv/Scripts/python.exe'), '-B', str(Path(__file__)), 'verify', '--token', nonce]
            raise SystemExit(run_child(command, ROOT, 15))
        if args.reuse_only:
            raise RuntimeError('Start the persistent demo seeder separately before this gate')
        token = uuid4().hex
        # Launch the project runtime directly: Windows venv launchers redirect
        # to another PID, which cannot be cleaned up by killing only the launcher.
        source = str(Path(__file__).resolve())
        bootstrap = (
            "import sys,runpy; sys.path[:0]=" + repr([str(ROOT/'scripts'), str(ROOT/'.cache/bt2a/venv/Lib/site-packages')])
            + "; sys.argv=" + repr([source,'serve','--token',token])
            + "; runpy.run_path(" + repr(source) + ",run_name='__main__')"
        )
        command = [str(ROOT / '.runtime/python/python.exe'), '-I', '-B', '-c', bootstrap]
        with (WORK / "seeder.log").open("ab") as output:
            child = subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
        persistent = False
        try:
            deadline = time.monotonic() + 35
            while time.monotonic() < deadline:
                value = status()
                if value.get('token') == token and value.get('state') == 'running':
                    if value['pid'] != child.pid:
                        raise RuntimeError('Unexpected seeder process redirection')
                    command = [str(ROOT / '.cache/bt2a/venv/Scripts/python.exe'), '-B', str(Path(__file__)), 'verify', '--token', token]
                    if run_child(command, ROOT, 15) != 0:
                        raise RuntimeError('New seeder READY verification failed')
                    if child.poll() is not None:
                        raise RuntimeError('Seeder exited after verification')
                    persistent = True
                    return
                if child.poll() is not None:
                    raise RuntimeError('Demo seeder failed; inspect .cache/bt2a/demo/seeder.log')
                time.sleep(.1)
            raise TimeoutError('Demo startup deadline')
        finally:
            if not persistent:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=10)
                save({'state':'failed','token':token,'pid':child.pid,'reason':'startup_or_verification_failed'})
    if args.mode == "stop":
        value = status()
        if value.get("state") != "running":
            print("Demo seeder already stopped")
            return
        import ctypes
        from ctypes import wintypes
        kernel, handle, _ = process_handle(value["pid"], value["creation"])
        try:
            temporary = WORK / ("stop-" + uuid4().hex + ".tmp")
            temporary.write_text(json.dumps({"token": value["token"]}), encoding="utf-8")
            os.replace(temporary, WORK / "stop.json")
            if kernel.WaitForSingleObject(handle, 10000) != 0:
                raise TimeoutError("Seeder did not exit; no unrelated process was killed")
            code = wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 0:
                raise RuntimeError("Seeder exited abnormally")
            now = status()
            if now.get("token") != value["token"] or now.get("state") != "stopped":
                raise RuntimeError("Seeder stop receipt missing")
            print("Demo seeder stopped with exit 0; generated data retained")
            return
        finally:
            kernel.CloseHandle(handle)
    host = Path(args.host).resolve()
    if not args.host or not host.is_file() or not host.is_relative_to(ROOT / ".cache/bt2a"):
        raise ValueError("Pass the validated isolated BtEngineHost.exe with --host")
    data = WORK / "data"
    data.mkdir(exist_ok=True)
    (WORK / "downloads").mkdir(exist_ok=True)
    sys.path.insert(0, str(ROOT / "src"))
    from mediadock.services.settings_service import SettingsService
    settings = SettingsService(data / "settings.json")
    settings.set("tool_updates", {"check_on_startup": False, "auto_install": False,
                                 "frequency": "daily", "channel": "stable"}, save=True)
    settings.set("download_directory", str(WORK / "downloads"), save=True)
    env = dict(os.environ)
    env.update(MEDIADOCK_PROJECT_ROOT=str(ROOT), MEDIADOCK_DATA_DIR=str(data),
               MEDIADOCK_BT_HOST=str(host), PYTHONPATH=str(ROOT / "src"),
               TEMP=str(WORK), TMP=str(WORK), PYTHONNOUSERSITE="1")
    env.pop("MEDIADOCK_BT_PYTHON", None)
    env.pop("PYTHONHOME", None)
    if args.mode == "smoke":
        env["QT_QPA_PLATFORM"] = "offscreen"
    # Windows venv launchers have a different PID from their Python child.
    bootstrap = (
        "import sys,runpy; sys.path.insert(0,'scripts'); from bt_demo import record_gui; "
        "record_gui(__import__('os').environ['MEDIADOCK_BT_HOST']); "
        "runpy.run_module('mediadock',run_name='__main__')"
    )
    command = [str(ROOT / ".venv/Scripts/python.exe"), "-B", "-c", bootstrap]
    if args.mode == "smoke":
        command.append("--smoke-test")
    child = subprocess.Popen(command, cwd=ROOT, env=env)
    raise SystemExit(child.wait())


if __name__ == "__main__":
    main()
