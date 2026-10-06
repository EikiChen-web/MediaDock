from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest

from mediadock.core.bt_transfer import (
    assert_unique, hashes, make_bt_task, overlaps, priorities, safe_relative,
    validate_files, validate_network, verify_root,
)
from mediadock.core.file_transfer import engine_id
from mediadock.services.database import Database
from mediadock.services.download_engine_router import DownloadEngineRouter
from mediadock.services.task_queue import TaskQueue


def metadata():
    return {"hashes": {"v1": "1" * 40, "v2": "2" * 64}, "name": "fixture",
            "metadata_key": "3" * 64, "files": [
                {"index": 0, "path": "folder/a.bin", "size": 100, "pad": False, "symlink": False},
                {"index": 1, "path": "folder/b.bin", "size": 200, "pad": False, "symlink": False}]}


@pytest.mark.parametrize("path", ["/a", "../a", "a/../b", "C:/a", "a\\b", "a:secret",
    "con.txt", "LPT1", "NUL", "a.", "a ", "a//b", "a/", "a\x00b", ".mediadock-owner.json"])
def test_paths_reject_unsafe(path):
    with pytest.raises(ValueError):
        safe_relative(path)


def test_file_identity_is_not_case_sensitive_title():
    files = metadata()["files"]
    files[1]["path"] = "FOLDER/A.BIN"
    with pytest.raises(ValueError):
        validate_files(files)


def test_path_prefix_conflict_with_intervening_sorted_name():
    files = [{"index": i, "path": p, "size": 1} for i, p in enumerate(["a", "a-keep", "a/b"])]
    with pytest.raises(ValueError, match="目录路径冲突"):
        validate_files(files)


def test_v2_not_truncated_and_hybrid_aliases_conflict():
    with pytest.raises(ValueError):
        hashes({"v1": "a" * 64})
    assert overlaps({"v2": "2" * 64}, metadata()["hashes"])
    task = {"id": "existing", "raw_options": {"bt": metadata()}}
    with pytest.raises(ValueError, match="相同 BT"):
        assert_unique({"v1": "1" * 40}, [task])
    assert_unique({"v1": "1" * 40}, [task], "existing")


def test_selection_requires_nonempty_nonpad():
    files = metadata()["files"]
    with pytest.raises(ValueError):
        priorities(files, [0, 0])
    files[1]["pad"] = True
    with pytest.raises(ValueError):
        priorities(files, [0, 4])
    files[0]["size"] = 0
    with pytest.raises(ValueError):
        priorities(files, [4, 0])


@pytest.mark.parametrize("source", ["magnet:?xt=urn:btih:" + "a" * 40 + "&ws=https://example.com/data",
    "magnet:?xt=urn:btih:" + "a" * 40 + "&tr=udp://example.com:80/announce",
    "magnet:?xt=urn:btih:" + "a" * 40 + "&x.pe=example.com:80"])
def test_loopback_does_not_leak_external_sources(source):
    with pytest.raises(ValueError):
        validate_network("loopback", source)


def test_no_proxy_fallback_and_explicit_local_peer():
    with pytest.raises(ValueError):
        validate_network("proxy")
    assert validate_network("loopback", "magnet:?xt=urn:btih:" + "a" * 40 + "&x.pe=127.0.0.1:1234") == [["127.0.0.1", 1234]]


def test_reservation_and_marker_are_required(tmp_path):
    task = make_bt_task(metadata(), str(tmp_path), [4, 0], "loopback")
    bt = task["raw_options"]["bt"]
    assert Path(bt["root"]).parent == tmp_path
    verify_root(bt["root"], task["id"], bt["hashes"], bt["files"])
    marker = Path(bt["root"]) / ".mediadock-owner.json"
    marker.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        verify_root(bt["root"], task["id"], bt["hashes"], bt["files"])


class Manager:
    def __init__(self):
        self.active = set()
        self.started = []
    def start_task(self, task):
        self.active.add(task["id"])
        self.started.append(task["id"])
    def stop_task(self, task_id):
        pass
    def is_running(self, task_id):
        return task_id in self.active


def test_queue_keeps_slot_until_bt_stop_ack(tmp_path):
    manager = Manager()
    queue = TaskQueue(process_manager=manager)
    first = queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], "loopback"), start=True)
    queue.update_bt(first["id"], first["raw_options"]["bt"], phase="checking")
    second = queue.enqueue({"url": "https://example.org/video"})
    queue.pause(first["id"])
    queue.resume(first["id"])
    assert manager.started == [first["id"]]
    assert first["id"] in queue.running_ids
    manager.active.clear()
    queue.process_stopped(first["id"])
    assert manager.started[-1] == second["id"]


def test_bt_restore_never_auto_resumes_or_shares(tmp_path):
    database = Database(tmp_path / "tasks.db")
    task = make_bt_task(metadata(), str(tmp_path), [4, 0], "loopback")
    task["status"] = "sharing"
    task["raw_options"]["bt"]["share"] = True
    database.upsert_task(task)
    restored = TaskQueue(database, auto_resume=True).get_task(task["id"])
    assert restored["status"] == "paused"
    assert not restored["raw_options"]["bt"]["share"]
    assert json.loads(json.dumps(restored["raw_options"])) == restored["raw_options"]
    database.close()


@pytest.mark.parametrize("restored", [False, True])
def test_bt_updates_persist_current_namespace(tmp_path, restored):
    database = Database(tmp_path / "tasks.db")
    task = make_bt_task(metadata(), str(tmp_path), [4, 0], "loopback")
    if restored:
        database.upsert_task(task)
        queue = TaskQueue(database)
    else:
        queue = TaskQueue(database)
        queue.enqueue(task)
    bt = deepcopy(queue.get_task(task["id"])["raw_options"]["bt"])
    bt.update(uploaded=123456, selected_complete=True, resume_generation=7)
    queue.update_bt(task["id"], bt)
    persisted = database.get_task(task["id"])["raw_options"]["bt"]
    assert persisted["uploaded"] == 123456
    assert persisted["resume_generation"] == 7
    assert persisted["selected_complete"]
    database.close()


def test_router_preserves_legacy_and_rejects_unknown():
    assert engine_id({"raw_options": {}}) == "yt_dlp"
    assert engine_id({"raw_options": {"bt": {"schema": 1, "engine": "libtorrent_bt"}}}) == "libtorrent_bt"
    with pytest.raises(ValueError):
        engine_id({"raw_options": {"bt": {"schema": 1, "engine": "unknown"}}})
    router = DownloadEngineRouter(None, None)
    with pytest.raises(ValueError):
        router.start_task({"raw_options": {"bt": {"schema": 1, "engine": "libtorrent_bt"}}})
    assert "libtorrent" not in sys.modules
