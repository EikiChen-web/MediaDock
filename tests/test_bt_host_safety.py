from types import SimpleNamespace
import time

import pytest

from mediadock.bt_host import Host, raw_paths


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
    prior = tmp_path / "resume"
    prior.mkdir()
    path = prior / "abc.resume"
    path.write_bytes(b"previous-valid-checkpoint")
    (prior / "abc.1.tmp").write_bytes(b"interrupted-old-save")
    removed = []
    host = Host.__new__(Host)
    host.root = tmp_path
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
