from types import SimpleNamespace
import time

import pytest

from mediadock.bt_host import Host, raw_paths
from mediadock.core.bt_network import default_profile


@pytest.mark.parametrize('op', ['trackers', 'announce'])
def test_maintenance_rejects_tracker_reinjection_before_any_native_call(op):
    calls = []
    host = Host.__new__(Host)
    host.generation = 'owned'; host.pending = {}
    host.entries = {'abc': {'attempt': 1, 'maintenance': True,
        'handle': SimpleNamespace(torrent_file=lambda: calls.append('torrent_file'),
                                status=lambda: calls.append('status'))}}
    with pytest.raises(ValueError, match='文件维护期间'):
        host.dispatch({'request': 'owned', 'task': 'abc', 'attempt': 1,
                       'generation': 'owned', 'op': op, 'data': {}})
    assert not calls


@pytest.mark.parametrize("preview", [False, True])
def test_stop_freezes_final_traffic_before_save_or_removal(preview):
    calls = []
    host = Host.__new__(Host)
    host.pending = {"abc": {"stage": "pause"}}
    def snapshot():
        calls.append("snapshot")
        return SimpleNamespace(total_download=8192, total_upload=3072,
            total_payload_download=4096, total_payload_upload=2048)
    handle = SimpleNamespace(status=snapshot, save_resume_data=lambda flags: calls.append("save"))
    host.lt = SimpleNamespace(save_resume_flags_t=SimpleNamespace(flush_disk_cache=1, save_info_dict=2))
    host.session = SimpleNamespace(remove_torrent=lambda value: calls.append("remove"))
    host.after_pause("abc", {"preview": preview, "handle": handle})
    assert calls == ["snapshot", "remove" if preview else "save"]
    assert host.pending["abc"]["traffic"] == {"download": 8192, "upload": 3072,
        "payload_download": 4096, "payload_upload": 2048}


@pytest.mark.parametrize("private", [0, 1])
def test_malformed_torrent_nodes_are_rejected_before_native_info_or_add(private):
    from test_bt_metainfo_rc5 import encode
    calls = []
    value = {b"nodes": [[b"private-node.example.invalid", 0]],
             b"info": {b"name": b"fixture", b"private": private}}
    host = Host.__new__(Host)
    host.lt = SimpleNamespace(bdecode=lambda data: value, torrent_info=lambda data: calls.append(data))
    with pytest.raises(ValueError, match="nodes 端口"):
        host.load_info(encode(value))
    assert calls == []
    assert value[b"info"][b"private"] == private


@pytest.mark.parametrize("paths", [(b"A", b"a"), ("é".encode(), "e\u0301".encode())])
def test_original_v2_tree_collision_is_rejected_before_native_rename(paths):
    tree = {name: {b"": {b"length": 1}} for name in paths}
    native = SimpleNamespace(bdecode=lambda data: {b"info": {b"name": b"fixture", b"file tree": tree}})
    with pytest.raises(ValueError, match="路径冲突"):
        raw_paths(native, b"fixture")


def test_resume_initial_checked_does_not_authorize_payload(tmp_path):
    calls = []
    handle = SimpleNamespace(force_recheck=lambda: calls.append("recheck"),
                             prioritize_files=lambda values: calls.append(values))
    class Checked:
        def __init__(self):
            self.handle = handle
    host = Host.__new__(Host)
    entry = {"handle": handle, "preview": False, "checked": False,
             "recheck_requested": False, "bt": {"priorities": [4, 0]}}
    host.entries = {"abc": entry}
    host.pending = {}
    host.session = SimpleNamespace(pop_alerts=lambda: [Checked()])
    host.lt = SimpleNamespace(torrent_checked_alert=Checked)
    host.poll()
    assert calls == ["recheck"] and not entry["checked"]
    host.poll()
    assert calls == ["recheck", [4, 0]] and entry["checked"]


def test_checkpoint_replace_failure_retains_prior_and_other_task(tmp_path, monkeypatch):
    class Save:
        def __init__(self, handle):
            self.handle = handle
            self.params = object()
    class Other:
        pass
    class Handle:
        pass
    handle = Handle()
    prior = tmp_path / "resume" / ("0" * 32) / ("0" * 32)
    prior.mkdir(parents=True)
    path = prior / "abc.resume"
    path.write_bytes(b"previous-valid-checkpoint")
    (prior / "abc.1.tmp").write_bytes(b"interrupted-old-save")
    removed = []
    host = Host.__new__(Host)
    host.root = tmp_path
    host.profile = default_profile()
    host.entries = {"abc": {"handle": handle, "saved": False, "error": "", "preview": False},
                    "def": {"handle": Handle()}}
    host.pending = {"abc": {"stage": "save", "deadline": time.monotonic() + 20}}
    host.session = SimpleNamespace(pop_alerts=lambda: [Save(handle)], remove_torrent=removed.append)
    host.lt = SimpleNamespace(torrent_checked_alert=Other, file_prio_alert=Other,
        torrent_paused_alert=Other, torrent_resumed_alert=Other, save_resume_data_alert=Save,
        write_resume_data_buf=lambda params: b"new-checkpoint")
    def denied(*args):
        raise PermissionError("sensitive-personal-path")
    monkeypatch.setattr("mediadock.bt_host.os.replace", denied)
    host.poll()
    assert path.read_bytes() == b"previous-valid-checkpoint"
    assert removed == [handle]
    assert "def" in host.entries
    assert not host.entries["abc"]["saved"]
    assert "sensitive" not in host.entries["abc"]["error"]
    assert [p.name for p in prior.glob("*.tmp")] == ["abc.1.tmp"]
