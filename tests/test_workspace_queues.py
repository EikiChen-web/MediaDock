"""RC3 scheduler ownership, migration identity and global drain contracts."""
from copy import deepcopy
import json
import sqlite3

import pytest

from mediadock.core.bt_transfer import make_bt_task
from mediadock.core.file_transfer import make_file_task
from mediadock.core.queue_policy import RECOMMENDED, legacy_policy
from mediadock.services.database import Database
from mediadock.services.workspace_coordinator import DownloadCoordinator, VideoQueue, HttpQueue, BtQueue
from test_bt_core import metadata


class Engines:
    def __init__(self):
        self.active = set()
        self.started = []
        self.stopped = []
        self.broken = set()

    def start_task(self, task):
        if task["queue_kind"] in self.broken:
            raise RuntimeError("isolated failure")
        self.started.append(task["id"])
        self.active.add(task["id"])

    def stop_task(self, identity):
        self.stopped.append(identity)

    def is_running(self, identity):
        return identity in self.active

    @property
    def has_active_processes(self):
        return bool(self.active)


def tasks(tmp_path):
    video = {"id": "video", "url": "https://example.test/video", "proxy_mode": "direct"}
    http = make_file_task("https://example.test/a.bin", str(tmp_path), "a.bin")
    bt = make_bt_task(metadata(), str(tmp_path), [4, 0], "loopback")
    return video, http, bt


def coordinator(tmp_path, caps=None):
    engines = Engines()
    owner = DownloadCoordinator(Database(tmp_path / "tasks.db"), engines,
                                policy={**RECOMMENDED, **(caps or {})})
    return owner, engines


def test_independent_owners_active_sets_and_scoped_start(tmp_path):
    owner, engines = coordinator(tmp_path, {"video": 1, "file": 1, "bt": 1})
    values = [owner.enqueue(task) for task in tasks(tmp_path)]
    assert [type(owner.queue_for(kind)) for kind in ("video", "http", "bt")] == [VideoQueue, HttpQueue, BtQueue]
    assert len({id(queue._tasks) for queue in owner.queues.values()}) == 3
    assert len({id(queue._running) for queue in owner.queues.values()}) == 3
    owner.pump(kind="video")
    assert engines.started == [values[0]["id"]]
    owner.enqueue({"id": "video-next", "url": "https://example.test/next"}, start=True)
    owner.pump(kind="http"); owner.pump(kind="bt")
    assert set(engines.started) == {task["id"] for task in values}
    assert owner.get_task("video-next")["status"] == "pending"
    assert owner.category_usage() == {"video": 1, "file": 1, "bt": 1}
    assert all({task["queue_kind"] for task in queue.tasks} == {kind} for kind, queue in owner.queues.items())
    bt = deepcopy(values[2]["raw_options"]["bt"]); bt["phase"] = "waiting_peers"
    owner.update_bt(values[2]["id"], bt, phase="waiting_peers")
    assert owner.category_usage() == {"video": 1, "file": 1, "bt": 1}


def test_lower_cap_preserves_healthy_writer_and_failure_isolation(tmp_path):
    owner, engines = coordinator(tmp_path, {"video": 2})
    owner.enqueue({"id": "a", "url": "https://example.test/a"}, start=True)
    owner.enqueue({"id": "b", "url": "https://example.test/b"}, start=True)
    owner.configure_policy({**RECOMMENDED, "video": 1})
    owner.enqueue({"id": "c", "url": "https://example.test/c"}, start=True)
    assert owner.queue_for("video").running_ids == {"a", "b"}
    assert engines.stopped == [] and "c" not in engines.started
    engines.active.remove("a"); owner.complete("a")
    assert "c" not in engines.started
    engines.active.remove("b"); owner.complete("b")
    assert "c" in engines.started
    engines.active.remove("c"); owner.complete("c")
    engines.broken.add("video")
    owner.enqueue({"id": "failure", "url": "https://example.test/fail"}, start=True)
    http = owner.enqueue(tasks(tmp_path)[1], start=True)
    assert owner.get_task("failure")["status"] == "failed"
    assert http["id"] in engines.active


def test_global_stop_retains_uncertain_permits_until_three_confirmations(tmp_path):
    owner, engines = coordinator(tmp_path)
    values = [owner.enqueue(task, start=True) for task in tasks(tmp_path)]
    assert not owner.shutdown(timeout=0)
    assert len(owner.running_ids) == 3 and owner.scheduling_blocked
    assert owner.summary()["active"] == 3
    for task in values[:2]:
        engines.active.remove(task["id"])
        owner.process_stopped(task["id"])
    assert not owner.safe and len(owner.queue_for("bt").running_ids) == 1
    owner.enqueue({"id": "later", "url": "https://example.test/later"}, start=True)
    assert "later" not in engines.started
    engines.active.remove(values[2]["id"]); owner.process_stopped(values[2]["id"])
    assert owner.safe
    assert all(owner.get_task(task["id"])["status"] == "paused" for task in values)


def test_legacy_shared_policy_is_migration_input_without_global_limit(tmp_path):
    owner, engines = coordinator(tmp_path)
    owner.configure_policy(legacy_policy(), shared_limit=1)
    for task in tasks(tmp_path):
        owner.enqueue(task, start=True)
    assert len(owner.running_ids) == 3
    assert owner.policy["mode"] == "independent"
    assert not hasattr(owner, "max_concurrent")


def test_rc2_migration_changes_only_identity_columns_and_restores_owners(tmp_path):
    path = tmp_path / "rc2.db"
    raw_values = [json.dumps({"engine": "yt-dlp", "resume": {"exact": "A%2FB"}}),
                  json.dumps({"file_transfer": {"schema": 1, "engine": "aria2_http", "attempt": 7,
                      "target": str(tmp_path / "original.bin"), "gid": "0123456789abcdef"}}),
                  json.dumps({"bt": {"schema": 1, "engine": "libtorrent_bt", "share": False,
                      "hashes": {"v1": "a" * 40}, "resume_state": "ready"}})]
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
        for version in range(1, 5):
            getattr(Database, f"_migration_{version:03d}")(connection)
            connection.execute("INSERT INTO schema_migrations VALUES (?, 'frozen')", (version,))
        for index, raw in enumerate(raw_values):
            connection.execute("INSERT INTO tasks(id, enqueue_seq, url, output_path, status, raw_options_json, created_at, updated_at) VALUES (?, ?, ?, ?, 'paused', ?, 'frozen', 'frozen')",
                               (str(index), index + 1, f"https://example.test/{index}", str(tmp_path / f"owned-{index}"), raw))
        before = [tuple(row) for row in connection.execute("SELECT * FROM tasks ORDER BY id")]
        old_columns = [row[1] for row in connection.execute("PRAGMA table_info(tasks)")]
    database = Database(path); database.migrate()
    with sqlite3.connect(path) as connection:
        assert connection.execute(f"SELECT {', '.join(old_columns)} FROM tasks ORDER BY id").fetchall() == before
        assert connection.execute("SELECT engine, queue_kind FROM tasks ORDER BY id").fetchall() == [
            ("yt_dlp", "video"), ("aria2_http", "http"), ("libtorrent_bt", "bt")]
    restored = DownloadCoordinator(database)
    assert [restored.queue_for(kind).tasks[0]["id"] for kind in ("video", "http", "bt")] == ["0", "1", "2"]
    assert all(task["status"] == "paused" for task in restored.tasks)
    assert not restored.running_ids


def test_wrong_owner_and_unknown_engine_fail_closed(tmp_path):
    owner, engines = coordinator(tmp_path)
    with pytest.raises(ValueError):
        owner.queue_for("video").enqueue(tasks(tmp_path)[1])
    from mediadock.services.download_engine_router import DownloadEngineRouter
    class Never:
        def start_task(self, _task):
            pytest.fail("unknown task reached engine")
    router = DownloadEngineRouter(Never(), Never(), Never())
    with pytest.raises(ValueError):
        router.start_task({"url": "https://example.test/", "engine": "unsupported"})
