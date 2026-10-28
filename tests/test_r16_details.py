"""R16 presentation contracts. Isolated tasks, no Host or network execution."""
from copy import deepcopy
from types import SimpleNamespace
import pytest

from mediadock.core.bt_transfer import make_bt_task
from mediadock.core.file_transfer import make_file_task, NAMESPACE
from mediadock.services.task_details import TaskDetailsService
from test_aria2_ui import backend, qapp
from test_bt_core import metadata


def owned_bt(backend, tmp_path, status='pending', phase=None, direct=False):
    meta = metadata(); mode = 'loopback'
    if direct:
        from mediadock.core.bt_network import new_profile
        meta['profile'] = new_profile('direct', consent=True, dht=True); mode = 'direct'
    task = make_bt_task(meta, str(tmp_path), [4, 0], mode)
    task['status'] = status
    if phase is not None: task['raw_options']['bt']['phase'] = phase
    return backend._queue.enqueue(task, start=False)


def test_n1_cancelled_task_is_distinct_from_paused_engine(backend, tmp_path):
    task = owned_bt(backend, tmp_path, 'cancelled', 'paused')
    backend._bt_details_id = task['id']
    view = backend.btDetails
    assert view.get('status_text') == '已取消'
    assert view.get('engine_phase_label') == '停机阶段（最后记录）'
    assert view['phase'] == 'paused' and task['status'] == 'cancelled'


def test_n2_failed_http_missing_classification_is_not_unstarted(qapp, tmp_path):
    task = make_file_task('http://127.0.0.1/inert', str(tmp_path), 'owned.bin')
    task.update(status='failed', error_message='isolated failure')
    task['raw_options'][NAMESPACE]['last_failure'] = {'code': '1'}
    service = TaskDetailsService()
    try:
        service.open(task, '')
        row = next(row for row in service.snapshot['basic'] if row['label'] == '上次错误分类')
        assert '未提供错误分类' in row['value'] and '未开始' not in row['value']
    finally: service.shutdown()


def test_n3_tracker_dht_and_rate_do_not_claim_discovery(backend, tmp_path):
    task = owned_bt(backend, tmp_path, direct=True)
    bt = task['raw_options']['bt']; bt.update(tracker_state='retrying', tracker_error=180)
    bt['profile']['dht'] = True
    bt['network_status'] = {'dht_nodes': 23}  # No observation timestamp: not live proof.
    backend._queue.queue_for('bt').update_bt(task['id'], bt)
    backend._bt_details_id = task['id']
    backend._settings_model.limit_for = lambda *_args: 409600
    view = backend.btDetails
    assert '180' in view.get('tracker_error_text', '') and '未确认' in view['tracker_error_text']
    assert '已启用' in view.get('dht_text', '') and '未验证' in view['dht_text']
    assert '400' in view.get('download_limit_text', '') and 'KiB/s' in view['download_limit_text']


def test_n4_file_manager_projects_labels_without_changing_identity(backend, tmp_path):
    task = owned_bt(backend, tmp_path, 'paused')
    assert backend.btController.openFiles(task['id'])
    before = deepcopy(backend._queue.get_task(task['id']))
    view = backend.btController.fileManagementState
    assert view.get('phase_text') == '已暂停' and view.get('profile_text') == '本机回环'
    assert view['phase'] == 'paused' and view['profile'] == 'loopback'
    assert backend._queue.get_task(task['id']) == before


@pytest.mark.parametrize('status,label', [('cancelled','已取消'),('paused','已暂停'),
    ('downloading','下载中'),('completed','已完成'),('failed','失败')])
def test_status_and_engine_phase_are_separate_readonly_projections(backend, tmp_path, status, label):
    task=owned_bt(backend,tmp_path,status,'paused')
    backend._bt_details_id=task['id']; before=deepcopy(backend._queue.get_task(task['id']))
    assert backend.btDetails['status_text']==label and backend.btDetails['engine_phase_text']=='已暂停'
    assert backend._queue.get_task(task['id'])==before
    if status!='downloading':
        from mediadock.services.task_queue import TaskQueue
        restored=TaskQueue(backend._database,queue_kind='bt',auto_resume=False).get_task(task['id'])
        assert restored['status']==status and restored['raw_options']['bt']['phase']=='paused'


@pytest.mark.parametrize('group,value,status,started,expected', [
    ('bt_phase','queued','pending',False,'未开始'),('resume',None,'pending',False,'未开始'),
    ('resume','未运行','pending',False,'未开始'),('tracker',None,'pending',False,'未开始'),
    ('resume',None,'paused',True,'无记录'),('failure',None,'failed',True,'未提供错误分类'),
    ('failure','','pending',False,'无记录'),('failure','unmapped_42','failed',True,'暂不可识别'),
    ('bt_phase',{'invalid':'fictional-sensitive'},'pending',False,'暂不可识别')])
def test_contextual_empty_unstarted_failure_and_unknown(group,value,status,started,expected):
    from mediadock.core.display_text import detail_code
    text=detail_code(group,value,status=status,started=started)
    assert expected in text and 'fictional-sensitive' not in text


@pytest.mark.parametrize('value,expected',[(None,'暂无'),(0,'暂无'),(180,'180'),(99999,'99999'),('bad','不可识别')])
def test_tracker_error_explanation_is_bounded_not_invented(backend,tmp_path,value,expected):
    task=owned_bt(backend,tmp_path);bt=task['raw_options']['bt'];bt['tracker_error']=value
    backend._queue.queue_for('bt').update_bt(task['id'],bt);backend._bt_details_id=task['id']
    text=backend.btDetails['tracker_error_text'];assert expected in text
    if type(value) is int and value:assert '具体原因未确认' in text


@pytest.mark.parametrize('value,expected',[(0,'不限速'),(409600,'400.0 KiB/s'),(1024,'1.0 KiB/s'),
    (-1,'无效'),(True,'无效'),('409600','无效'),(float('nan'),'无效'),(2**64,'无效')])
def test_rate_format_is_display_only_and_type_safe(backend,value,expected):
    assert expected in backend.formatRate(value)


@pytest.mark.parametrize('mode,private,expected',[('loopback',False,'本机回环'),('direct',False,'直连'),
    ('socks5',False,'SOCKS5'),('loopback',True,'本机回环')])
def test_file_manager_modes_and_private_flag_do_not_change_raw_values(backend,tmp_path,mode,private,expected):
    from mediadock.core.bt_network import new_profile
    meta=metadata();meta['profile']=(new_profile('direct',consent=True) if mode=='direct' else
        new_profile('socks5',consent=True,proxy_host='127.0.0.1',proxy_port=1080) if mode=='socks5' else meta.get('profile'))
    if meta['profile'] is None:meta.pop('profile')
    meta['private']=private
    task=backend._queue.enqueue(make_bt_task(meta,str(tmp_path),[4,0],mode),start=False)
    assert backend.btController.openFiles(task['id'])
    view=backend.btController.fileManagementState
    assert expected in view['profile_text'] and view['profile']==mode and view['private']==private


def test_no_task_and_dht_disabled_or_private_do_not_claim_nodes(backend,tmp_path):
    assert backend.btDetails=={} and backend.btController.fileManagementState['task_id']==''
    task=owned_bt(backend,tmp_path);backend._bt_details_id=task['id']
    assert backend.btDetails['dht_text']=='DHT已禁用'
    bt=task['raw_options']['bt'];bt['private']=True
    backend._queue.queue_for('bt').update_bt(task['id'],bt)
    assert '私有种子限制' in backend.btDetails['dht_text'] and '未验证' in backend.btDetails['dht_text']


@pytest.mark.parametrize('status,phase,label',[('cancelled','paused','已取消'),('paused','paused','已暂停'),
    ('pending','queued','等待'),('completed','paused','已完成'),('failed','paused','失败')])
def test_actual_qml_details_and_file_manager_use_projection(backend,qapp,tmp_path,status,phase,label):
    from PySide6.QtCore import QObject
    from mediadock.app import dispose_qml_engine
    from test_workspace_ui import scene
    from test_bt_tracker_selection_qml import settle
    task=owned_bt(backend,tmp_path,status,phase);before=deepcopy(backend._queue.get_task(task['id']))
    engine,window,warnings=scene(backend)
    try:
        backend.openTaskDetails(task['id']);settle(qapp)
        text=window.findChild(QObject,'btTaskState').property('text')
        assert '任务：'+label in text
        if status in {'cancelled','completed','failed'}:assert '停机阶段（最后记录）' in text
        if status=='pending':assert '未开始' in window.findChild(QObject,'btRecoveryAndTracker').property('text')
        assert 'DHT已禁用' in window.findChild(QObject,'btDhtExplanation').property('text')
        window.findChild(QObject,'btDetailsDialog').close();settle(qapp)
        assert backend.btController.openFiles(task['id']);settle(qapp)
        subtitle=window.findChild(QObject,'btFileManagerSubtitle').property('text')
        assert label in subtitle and '本机回环' in subtitle and 'loopback' not in subtitle
        window.findChild(QObject,'btFilesWindow').close();settle(qapp)
        assert backend._queue.get_task(task['id'])==before
        assert not warnings,warnings
    finally:dispose_qml_engine(engine)


@pytest.mark.parametrize('state,expected',[('applied','引擎已确认'),('pending','待引擎确认'),('failed','应用失败')])
def test_actual_rate_ack_label_and_raw_diagnostic_survive(backend,qapp,tmp_path,monkeypatch,state,expected):
    from PySide6.QtCore import QObject
    from mediadock.app import dispose_qml_engine
    from test_workspace_ui import scene
    from test_bt_tracker_selection_qml import settle
    task=owned_bt(backend,tmp_path);backend._settings_model.limit_for=lambda _kind,direction='download':409600 if direction=='download' else 0
    backend.btController._rate_status={'state':state}
    engine,window,warnings=scene(backend)
    copied=[]
    from mediadock.ui import backend as backend_module
    monkeypatch.setattr(backend_module.QGuiApplication,'clipboard',lambda:SimpleNamespace(setText=copied.append))
    try:
        backend.openTaskDetails(task['id']);settle(qapp)
        text=window.findChild(QObject,'btGlobalRateDetails').property('text')
        assert '400.0 KiB/s' in text and '不限速' in text and expected in text
        backend.copyBtDiagnostics()
        import json
        raw=json.loads(copied[0]);assert raw['download_limit']==409600 and raw['upload_limit']==0
        assert raw['phase']=='queued' and raw['task_status']=='pending'
        assert not warnings,warnings
    finally:dispose_qml_engine(engine)


def test_unknown_actual_codes_keep_diagnostic_value_and_never_look_unstarted(qapp,tmp_path):
    task=make_file_task('http://127.0.0.1/inert',str(tmp_path),'owned.bin')
    task.update(status='failed',error_code='future_code_42')
    task['raw_options'][NAMESPACE]['last_failure']={'category':'future_class_42','code':42}
    service=TaskDetailsService()
    try:
        service.open(task,'');rows=str(service.snapshot['basic'])
        assert '暂不可识别' in rows and '未开始' not in rows and 'future_code_42' not in rows
        assert service.snapshot['diagnostics']['error_code']=='future_code_42'
        assert 'future_code_42' in service.diagnostic_markdown().replace('\\_', '_')
    finally:service.shutdown()
