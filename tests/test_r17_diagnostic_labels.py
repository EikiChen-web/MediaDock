"""Label/value trust boundary tests; fictional data, no real processes/network."""
import pytest

from mediadock.core.file_transfer import make_file_task
from test_task_details import service, app


def http_failure(service, tmp_path):
    task = make_file_task('http://127.0.0.1/inert', str(tmp_path), 'owned.bin')
    task.update(status='failed', error_code='rpc_stop_uncertain')
    service.open(task, '')


def test_fixed_stop_recovery_label_is_not_a_posix_path(service, tmp_path):
    http_failure(service, tmp_path)
    text = service.diagnostic_markdown()
    line = next(line for line in text.splitlines() if line.startswith('- 停止'))
    assert line.startswith('- 停止 / 恢复：') and '路径已隐藏' not in line


def test_other_existing_slash_label_preserves_structure(service, tmp_path):
    http_failure(service, tmp_path)
    service._snapshot['requested'] = [{'label':'速度（字节/秒）','value':'123'}]
    assert '- 速度（字节/秒）：123' in service.diagnostic_markdown()


@pytest.mark.parametrize('value,private', [
    (r'C:\Users\FictionalPerson\owned.bin', 'FictionalPerson'),
    (r'\\fictional-server\share\owned.bin', 'fictional-server'),
    ('/home/fictional-person/owned.bin', 'fictional-person'),
    ('https://fictional-private.invalid/owned?token=fictional-value', 'fictional-private.invalid'),
    ('Authorization: Bearer fictional-value', 'fictional-value'),
    ('Cookie: session=fictional-value', 'fictional-value'),
    ('token=fictional-value', 'fictional-value'),
    ('fictionalIdentifier0123456789abcdefghijklmnopqrstuvwxyz', 'fictionalIdentifier')])
def test_values_stay_redacted_even_under_fixed_labels(service,tmp_path,value,private):
    http_failure(service,tmp_path)
    service._snapshot['basic']=[{'label':'停止 / 恢复','value':value}]
    text=service.diagnostic_markdown()
    assert private not in text and '停止 / 恢复：' in text


@pytest.mark.parametrize('label', [
    '停止 / 恢复 /home/fictional-person/owned',
    r'C:\Users\FictionalPerson\owned',r'\\fictional-server\share\owned',
    'Authorization: Bearer fictional-value','Cookie: session=fictional-value',
    'https://fictional-private.invalid/owned',
    ['/home/fictional-person/owned'], {'Cookie':'fictional-value'},
    '未知标签\n# injected <img src=x> [click](https://fictional-private.invalid/)'])
def test_external_labels_cannot_acquire_fixed_label_trust(service,tmp_path,label):
    http_failure(service,tmp_path)
    service._snapshot['basic']=[{'label':label,'value':'<script> & [click](https://fictional-private.invalid/)'}]
    text=service.diagnostic_markdown()
    assert all(secret not in text for secret in ['FictionalPerson','fictional-person','fictional-server',
        'fictional-value','fictional-private.invalid','<img','<script>','\n# injected'])
    assert '&lt;script&gt;' in text and '\\[click\\]' in text
