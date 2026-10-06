import pytest
from types import SimpleNamespace
import time
from mediadock.bt_host import Host
from mediadock.core.bt_network import default_profile
from mediadock.services.bt_engine import metadata_timeout_code
from mediadock.ui.task_model import TaskListModel
from mediadock.core.bt_transfer import make_bt_task
from test_bt_core import metadata
from test_aria2_ui import backend, qapp


def test_metadata_visible_before_queued_alert_still_returns_observed_alert_time():
    class Other:
        pass
    class Metadata:
        def __init__(self, handle):
            self.handle = handle
    status = SimpleNamespace(download_payload_rate=0,upload_payload_rate=0,all_time_upload=0,
        total_payload_download=0,total_payload_upload=0,total_download=100,num_peers=1,num_seeds=1,is_seeding=False,paused=False)
    handle = SimpleNamespace(status=lambda:status, file_progress=lambda flag:[], get_peer_info=lambda:[], trackers=lambda:[])
    queued = [Metadata(handle)]
    def alerts():
        result = queued[:]
        queued.clear()
        return result
    host = Host.__new__(Host)
    host.generation = 'session'
    host.profile = default_profile()
    host.network_status = {"bound_port": 0, "listen_error": 0, "dht_bootstrap": False}
    host.pending = {}
    host.session = SimpleNamespace(pop_alerts=alerts, listen_port=lambda:1234,
        status=lambda:SimpleNamespace(dht_nodes=0))
    names = ['peer_connect_alert','peer_error_alert','peer_disconnected_alert','torrent_checked_alert',
        'file_prio_alert','torrent_paused_alert','torrent_resumed_alert','save_resume_data_alert',
        'save_resume_data_failed_alert','torrent_removed_alert','file_error_alert','torrent_error_alert','tracker_error_alert',
        'tracker_announce_alert','tracker_reply_alert']
    host.lt = SimpleNamespace(**{name:Other for name in names}, metadata_received_alert=Metadata,
                              file_progress_flags_t=SimpleNamespace(piece_granularity=0))
    host.entries = {'abc':{'handle':handle,'attempt':1,'preview':True,'bt':None,'phase':'metadata',
        'checked':False,'priority_confirmed':False,'error':'','tracker_error':0,'resume_state':'none',
        'tracker_config': {'schema':1,'original':[],'effective':[],'revision':0,'applied_revision':None},
        'discovery_started':time.monotonic(), 'discovery':{'metadata_received_ms':None,'peer_connected_ms':None}}}
    host.metadata = lambda entry:{'files':[]}
    result = host.dispatch({'request':'abc','task':'abc','attempt':1,'generation':'session','op':'status','data':{}})
    assert result['metadata'] == {'files':[]}
    assert result['discovery']['metadata_received_ms'] is not None
    assert not queued and result['payload'] == 0


def test_metadata_event_failure_does_not_close_other_writers():
    class Other: pass
    class Metadata:
        def __init__(self, handle): self.handle = handle
    calls = []
    handle = SimpleNamespace(replace_trackers=lambda rows: calls.append(("trackers", rows)),
                             pause=lambda: calls.append(("pause",)))
    healthy = SimpleNamespace()
    host = Host.__new__(Host)
    names = ['peer_connect_alert','peer_error_alert','peer_disconnected_alert','torrent_checked_alert',
        'file_prio_alert','torrent_paused_alert','torrent_resumed_alert','save_resume_data_alert',
        'save_resume_data_failed_alert','torrent_removed_alert','file_error_alert','torrent_error_alert',
        'tracker_error_alert','tracker_announce_alert','tracker_reply_alert']
    host.lt = SimpleNamespace(**{name: Other for name in names}, metadata_received_alert=Metadata)
    host.session = SimpleNamespace(pop_alerts=lambda: [Metadata(handle)], pause=lambda: pytest.fail("shared session paused"))
    host.pending = {}
    host.entries = {"preview": {"handle": handle, "preview": True, "discovery_started": time.monotonic(), "discovery": {}},
                    "healthy": {"handle": healthy, "preview": False, "error": ""}}
    def failed(_): raise ValueError("malformed/private path must not leak")
    host.metadata = failed
    host.poll()
    assert host.entries["preview"]["metadata_error"]
    assert host.entries["healthy"]["error"] == "" and len(host.entries) == 2
    assert calls == [("trackers", []), ("pause",)]
    assert "path" not in host.entries["preview"]["error"]


@pytest.mark.parametrize('snapshot,code', [
    ({'peers':1, 'discovery':{'peer_connected_ms':12}}, 'metadata_unavailable'),
    ({'peers':0, 'discovery':{'peer_connected_ms':0}}, 'metadata_unavailable'),
    ({'discovery':{'peer_error_code':10061}}, 'peer_connect_failed'),
    ({'peers':0, 'discovery':{'peer_connected_ms':516,'peer_error_code':10061}}, 'peer_connect_failed'),
    ({'peers':1, 'discovery':{'peer_connected_ms':516,'peer_error_code':10061}}, 'metadata_unavailable'),
    ({'tracker_error':10061, 'discovery':{'tracker_count':1}}, 'tracker_unavailable'),
    ({'discovery':{'explicit_peer_count':0,'tracker_count':0}}, 'no_peer_found'),
    ({}, 'metadata_timeout'),
])
def test_timeout_keeps_distinct_safe_reason(snapshot, code):
    assert metadata_timeout_code(snapshot) == code


def test_cancelled_and_stale_metadata_diagnostics_cannot_replace_current_preview(backend):
    controller = backend.btController
    controller.preview_generation = 4
    controller._preview_diagnostics = {'error_code':'no_peer_found','generation':4}
    controller._apply(3, 'preview', {'value':metadata(), 'error':'', 'cancelled':False,
                                    'diagnostics':{'error_code':'','generation':3}})
    assert controller.previewDiagnostics['generation'] == 4
    assert controller.preview is None
    controller.cancelPreview()
    controller._apply(4, 'preview', {'value':metadata(), 'error':'', 'cancelled':False,
                                    'diagnostics':{'error_code':'','generation':4}})
    assert controller.previewDiagnostics['error_code'] == 'cancelled'
    assert controller.preview is None


@pytest.mark.parametrize('peers,seeds,rate,waiting', [(1,1,0,True),(2,1,0,False),(1,1,128,False)])
def test_idle_sharing_is_not_an_error_or_a_leecher(qapp, tmp_path, peers, seeds, rate, waiting):
    task = make_bt_task(metadata(), str(tmp_path), [4,0], 'loopback')
    task['status'] = 'sharing'
    task['raw_options']['bt'].update(phase='sharing',connected_peers=peers,connected_seeds=seeds,upload_rate=rate)
    model = TaskListModel([task])
    text = model.data(model.index(0), model.RecoveryTextRole)
    assert ('等待下载方' in text) == waiting
    assert f'已连接下载方 {peers-seeds}' in text
    assert f'已连接做种方 {seeds}' in text
    assert task['status'] == 'sharing'
