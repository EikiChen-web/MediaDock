"""R2 loopback magnet, real Qt delivery, and GUI-owned sharing acceptance."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.parse import parse_qsl, urlencode, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts')]
from bt_demo import WORK as DEMO, record_gui
from bt_demo_support import atomic_json, run_child
from mediadock.services.bt_process import BtProcess
from mediadock.services.owned_process_job import OwnedProcessJob
from mediadock.services.bt_engine import metadata_timeout_code


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--id', required=True)
    parser.add_argument('--host', required=True)
    args = parser.parse_args()
    if not args.id.isalnum():
        raise ValueError('Alphanumeric ID required')
    work = ROOT / '.cache/bt2a' / args.id
    work.mkdir()
    host = str(Path(args.host).resolve())
    result = {'status':'RUNNING','checks':{},'cleanup':[], 'cleanup_errors':[]}
    owners, children = [], []
    backend = scene = None
    dead = socket.socket()
    dead.bind(('127.0.0.1',0))  # Bound, deliberately not listening; no port reuse race.
    bad_port = dead.getsockname()[1]

    def save():
        atomic_json(work / 'result.json', result)

    def probe(label, magnet, expected, duration=12):
        owner = BtProcess([host], work / label)
        owners.append(owner)
        samples = []
        start = time.monotonic()
        try:
            owner.request('preview','abc',1,{'network':'loopback','magnet':magnet,'path':''})
            while time.monotonic()-start < duration:
                value = owner.request('status','abc',1)
                samples.append(value)
                assert value['payload'] == 0
                if value['metadata'] and value['discovery']['metadata_received_ms'] is not None:
                    break
                time.sleep(.1)
            assert bool(samples[-1]['metadata']) == expected
            if expected:
                assert samples[-1]['discovery']['metadata_received_ms'] is not None
                assert samples[-1]['discovery']['peer_connected_ms'] is not None
            owner.stop_converged('abc',1)
            result['checks'][label] = {'elapsed':time.monotonic()-start, 'payload_max':max(s['payload'] for s in samples),
                'metadata':bool(samples[-1]['metadata']), 'files':samples[-1]['metadata']['files'] if expected else [],
                'discovery':samples[-1]['discovery'], 'tracker_error':samples[-1]['tracker_error'],
                'safe_timeout_code':None if expected else metadata_timeout_code(samples[-1])}
        finally:
            owner.close()
            atomic_json(work / (label+'-samples.json'), samples)
            assert owner.diagnostics()['exit_code'] == 0 and owner.exit_reason == 'normal_close'
            save()

    try:
        demo_command = [str(ROOT/'.venv/Scripts/python.exe'),'-B',str(ROOT/'scripts/bt_demo.py'),'start','--reuse-only']
        assert run_child(demo_command, ROOT, 50) == 0
        before = json.loads((DEMO/'status.json').read_text())
        stale = (DEMO/'magnet.txt').read_text().replace(str(before['peer']),str(bad_port))
        (DEMO/'magnet.txt').write_text(stale)
        endpoints = json.loads((DEMO/'endpoints.json').read_text())
        endpoints['generation'] = 'stale-test-generation'
        atomic_json(DEMO/'endpoints.json',endpoints)
        assert run_child(demo_command, ROOT, 50) == 0
        current = json.loads((DEMO/'status.json').read_text())
        endpoints = json.loads((DEMO/'endpoints.json').read_text())
        magnet = (DEMO/'magnet.txt').read_text()
        assert current['generation'] == before['generation'] == endpoints['generation']
        assert current['ready_nonce'] != before['ready_nonce']
        assert magnet == current['magnet'] and magnet != stale
        fields = parse_qsl(urlsplit(magnet).query)
        assert dict(fields)['x.pe'] == '127.0.0.1:'+str(current['peer'])
        result['checks']['ready_refresh'] = {'generation':current['generation'],'pid':current['pid'],
            'peer':current['peer'],'tracker':current['tracker'],'stale_replaced':True}
        def changed(xpe=None, tracker=None):
            return 'magnet:?' + urlencode([(k, xpe if k=='x.pe' and xpe else tracker if k=='tr' and tracker else v) for k,v in fields])
        bad_tracker = f'http://127.0.0.1:{bad_port}/announce'
        bad_peer = f'127.0.0.1:{bad_port}'
        probe('both_valid',magnet,True)
        probe('xpe_only_tracker_unavailable',changed(tracker=bad_tracker),True)
        probe('tracker_fallback_xpe_invalid',changed(xpe=bad_peer),True)
        probe('both_invalid',changed(xpe=bad_peer,tracker=bad_tracker),False,5)
        assert result['checks']['xpe_only_tracker_unavailable']['discovery']['connect_peer_ms'] is not None

        data = DEMO/'gates'/args.id
        data.mkdir(parents=True)
        os.environ.update(MEDIADOCK_PROJECT_ROOT=str(ROOT),MEDIADOCK_DATA_DIR=str(data),MEDIADOCK_BT_HOST=host,
            QT_QPA_PLATFORM='offscreen',QT_QUICK_CONTROLS_STYLE='Basic',TEMP=str(work),TMP=str(work))
        os.environ.pop('MEDIADOCK_BT_PYTHON',None)
        from PySide6.QtCore import QThread, QUrl
        from PySide6.QtWidgets import QApplication
        from PySide6.QtQml import QQmlApplicationEngine
        from mediadock.ui.backend import AppBackend
        from mediadock.app import dispose_qml_engine
        app = QApplication.instance() or QApplication([])
        backend = AppBackend()
        backend._tool_updates.savePreferences(False,False,'daily','stable')
        for name in ('_startup_diagnostics_timer','_startup_update_timer','_proxy_timer'):
            getattr(backend,name).stop()
        scene = QQmlApplicationEngine()
        warnings = []
        scene.warnings.connect(lambda values:warnings.extend(v.toString() for v in values))
        scene.setInitialProperties({'backend':backend})
        scene.load(QUrl.fromLocalFile(str(ROOT/'src/mediadock/qml/Main.qml')))
        assert scene.rootObjects()
        for name in ('_startup_diagnostics_timer','_startup_update_timer','_proxy_timer'):
            getattr(backend,name).stop()
        def until(predicate,timeout=30):
            end = time.monotonic()+timeout
            while time.monotonic()<end:
                app.processEvents()
                if predicate():
                    return
                time.sleep(.01)
            raise TimeoutError('GUI gate deadline')
        controller = backend.btController
        calls, threads = [], []
        request = controller.owner.request
        def observed(op,*args,**kwargs):
            if op == 'preview':
                calls.append(args[2].copy())
            return request(op,*args,**kwargs)
        controller.owner.request = observed
        controller.stateChanged.connect(lambda:threads.append(QThread.currentThread() == app.thread()))
        began = time.monotonic()
        controller.readSource(magnet,'loopback')
        until(lambda:not controller.busy,20)
        assert controller.ready, controller.message
        assert calls[-1]['magnet'] == magnet and calls[-1]['network'] == 'loopback'
        assert all(threads)
        result['checks']['GUI_metadata'] = {'elapsed':time.monotonic()-began, 'owner_thread':True,
            'ipc_preserved_magnet':True,'diagnostics':controller.previewDiagnostics}
        controller.files.selectAll(False)
        row = next(i for i,r in enumerate(controller.files.rows) if r['path']=='Demo/small.bin')
        controller.files.selectRow(row,True)
        assert controller.enqueue(str(data),True,0,0)
        until(lambda:bool(backend._queue.tasks))
        task_id = backend._queue.tasks[0]['id']
        def task():
            return backend._queue.get_task(task_id)
        until(lambda:task()['status']=='completed',30)
        controller.share(task_id)
        until(lambda:task()['status']=='sharing',30)
        until(lambda:task()['raw_options']['bt'].get('phase')=='sharing',15)
        assert task()['raw_options']['bt'].get('upload_rate',0)==0
        idle = task()['raw_options']['bt']
        assert idle.get('connected_peers',0) == idle.get('connected_seeds',0)
        result['checks']['idle_sharing'] = {'upload_rate':0, 'connected_leechers':0,
            'connected_seeds':idle.get('connected_seeds',0), 'phase':idle['phase']}
        record_gui(host)

        def launch_leecher(label):
            output = (work/(label+'.stdout')).open('wb')
            errors = (work/(label+'.stderr')).open('wb')
            process = subprocess.Popen([str(ROOT/'.venv/Scripts/python.exe'),'-B',str(ROOT/'scripts/bt_demo.py'),'leecher'],
                cwd=ROOT,stdout=output,stderr=errors,creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                job = OwnedProcessJob(process)
            except Exception:
                process.kill(); process.wait(timeout=10)
                output.close(); errors.close()
                raise
            children.append((process,job,output,errors))
            return process
        uploaded_before = task()['raw_options']['bt'].get('uploaded',0)
        child = launch_leecher('leecher-full')
        peak = [0]
        def done():
            peak[0] = max(peak[0],task()['raw_options']['bt'].get('upload_rate',0))
            return child.poll() is not None
        until(done,95)
        assert child.returncode == 0, (work/'leecher-full.stderr').read_text()
        until(lambda:task()['raw_options']['bt'].get('uploaded',0)>uploaded_before)
        assert peak[0]>0
        result['checks']['GUI_actual_upload'] = {'delta':task()['raw_options']['bt']['uploaded']-uploaded_before,
            'peak_rate':peak[0], 'leecher':json.loads((work/'leecher-full.stdout').read_text())}
        old_dirs = set((DEMO/'leechers').iterdir())
        partial = launch_leecher('leecher-stop')
        progress_path = [None]
        def received():
            for directory in set((DEMO/'leechers').iterdir())-old_dirs:
                path = directory/'progress.json'
                if path.exists() and json.loads(path.read_text())['received_bytes']>32768:
                    progress_path[0] = path
                    return True
            return False
        until(received,30)
        backend._queue.pause(task_id)
        until(lambda:not backend._engine_router.is_running(task_id),20)
        end = time.monotonic()+3
        until(lambda:time.monotonic()>=end,5)
        assert partial.poll() is None, 'Leecher exited before stop-sharing observation'
        first_progress = json.loads(progress_path[0].read_text())
        end = time.monotonic()+3
        until(lambda:time.monotonic()>=end,5)
        assert partial.poll() is None, 'Leecher exited during stop-sharing observation'
        second_progress = json.loads(progress_path[0].read_text())
        assert second_progress['heartbeat'] > first_progress['heartbeat']
        first, second = first_progress['received_bytes'], second_progress['received_bytes']
        assert first == second and first < 1028096
        result['checks']['stop_sharing'] = {'received_after_drain':first,'received_three_seconds_later':second,
                                          'handle_stopped':True, 'leecher_alive':True,
                                          'heartbeat_advanced':True}
        children[-1][1].close()
        partial.wait(timeout=10)
        result['checks']['stop_sharing'].update(leecher_exit='intentional_job_cleanup', exit_code=partial.returncode)
        began = time.monotonic()
        controller.readSource(changed(xpe=bad_peer,tracker=bad_tracker),'loopback')
        until(lambda:not controller.busy,78)
        elapsed = time.monotonic()-began
        assert 60 <= elapsed < 78 and not controller.ready
        assert controller.previewDiagnostics['error_code'] in {'peer_connect_failed','tracker_unavailable','no_peer_found'}
        result['checks']['GUI_timeout'] = {'elapsed':elapsed,'diagnostics':controller.previewDiagnostics}
        controller.readSource(changed(xpe=bad_peer,tracker=bad_tracker),'loopback')
        controller.cancelPreview()
        until(lambda:not controller.busy,10)
        assert controller.previewDiagnostics['error_code']=='cancelled'
        assert not warnings, warnings
        result['checks']['GUI_cancel'] = True
        result['status'] = 'CHECKS_COMPLETED'
    except BaseException as error:
        result.update(status='FAILED', failure=type(error).__name__+': '+str(error))
        raise
    finally:
        for process,job,output,errors in children:
            try:
                job.close()
                process.wait(timeout=10)
                output.close(); errors.close()
            except Exception as error:
                result['cleanup_errors'].append('leecher: '+type(error).__name__)
        if backend is not None:
            try:
                backend.prepareExit()
                result['cleanup'].append(backend._bt_engine.owner.diagnostics())
            except Exception as error:
                result['cleanup_errors'].append('GUI: '+type(error).__name__)
        if scene is not None:
            try:
                dispose_qml_engine(scene)
            except Exception as error:
                result['cleanup_errors'].append('QML: '+type(error).__name__)
        for owner in owners:
            try:
                owner.close()
                result['cleanup'].append(owner.diagnostics())
            except Exception as error:
                result['cleanup_errors'].append('host: '+type(error).__name__)
        dead.close()
        if result['status'] == 'CHECKS_COMPLETED':
            clean = not result['cleanup_errors'] and all(v['exit_code']==0 and v['exit_reason']=='normal_close' for v in result['cleanup'])
            result['status'] = 'PASS' if clean else 'FAILED'
        save()
    assert result['status'] == 'PASS', result
    print(json.dumps(result),flush=True)


if __name__=='__main__':
    main()
