from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from mediadock.core.queue_policy import RECOMMENDED, legacy_policy, validate_policy
from mediadock.services.settings_service import SettingsService
from mediadock.services.task_queue import TaskQueue
from mediadock.services.bt_process import BtProcess, BtStopUncertain
from test_bt_core import metadata
from mediadock.core.bt_transfer import make_bt_task


class Manager:
    def __init__(self):
        self.active = set()
        self.started = []
        self.stops = []
        self.reason = ""
    def start_task(self, task):
        self.active.add(task["id"])
        self.started.append(task["id"])
    def stop_task(self, identity):
        self.stops.append(identity)
    def is_running(self, identity):
        return identity in self.active
    def admission_reason(self, task):
        return self.reason


def setup_queue(tmp_path, count=6):
    manager = Manager()
    queue = TaskQueue(process_manager=manager)
    queue.configure_policy({**RECOMMENDED, "bt": 3}, schedule=False)
    ids = []
    for number in range(count):
        meta = metadata()
        meta["hashes"] = {"v1": f"{number+1:040x}"}
        task = make_bt_task(meta, str(tmp_path), [4, 0], "loopback")
        task["raw_options"]["bt"]["attempt"] = 1
        ids.append(queue.enqueue(task)["id"])
    return queue, manager, ids


def waiting(queue, identity):
    bt = queue.get_task(identity)["raw_options"]["bt"]
    bt.update(phase="waiting_peers", connected_peers=0)
    queue.update_bt(identity, bt, phase="waiting_peers")


def test_independent_quotas_and_checking_one_http_video_overlap(tmp_path):
    queue, manager, ids = setup_queue(tmp_path)
    for number in range(3):
        queue.enqueue({"id": f"file{number}", "url": "https://x.org/file", "raw_options": {"file_transfer": {"target": str(tmp_path / f"file{number}.bin")}}})
    for number in range(2):
        queue.enqueue({"id": f"video{number}", "url": "https://x.org/video"})
    queue.pump()
    assert queue.category_usage() == {"bt": 1, "file": 2, "video": 1}
    assert queue.get_task(ids[1])["wait_reason"] == "等待 BT 校验额度"
    waiting(queue, ids[0])
    waiting(queue, ids[1])
    waiting(queue, ids[2])
    assert queue.category_usage() == {"bt": 3, "file": 2, "video": 1}
    assert queue.get_task(ids[3])["wait_reason"] == "等待 BT 额度"
    assert "file0" in manager.started and "video0" in manager.started
    assert not {"file2", "video1"}.intersection(manager.started)
    assert not set(ids[3:]).intersection(manager.started)


def test_limit_decrease_drains_and_increase_pumps(tmp_path):
    queue, manager, ids = setup_queue(tmp_path)
    queue.pump()
    for identity in ids[:3]: waiting(queue, identity)
    queue.configure_policy({**RECOMMENDED, "bt": 1})
    assert queue.category_usage()["bt"] == 3 and manager.stops == []
    queue.complete(ids[0]); queue.complete(ids[1])
    assert queue.category_usage()["bt"] == 1
    assert manager.started == ids[:3]
    queue.configure_policy({**RECOMMENDED, "bt": 4})
    assert manager.started[-1] == ids[3]


def test_shared_limit_preserved_with_one_bt_check_and_other_engines(tmp_path):
    queue, manager, ids = setup_queue(tmp_path, 2)
    queue.configure_policy(legacy_policy(), shared_limit=2, schedule=False)
    queue.enqueue({"id": "file", "url": "https://x.org/file", "raw_options": {"file_transfer": {"target": str(tmp_path / "file.bin")}}})
    queue.enqueue({"id": "video", "url": "https://x.org/video"})
    queue.pump()
    assert manager.started == [ids[0], "file"]
    assert queue.get_task(ids[1])["wait_reason"] == "等待 BT 校验额度"
    assert len(queue.running_ids) == 2
    waiting(queue, ids[0])
    assert manager.started == [ids[0], "file"]
    queue.complete("file")
    assert manager.started[-1] == ids[1] and len(queue.running_ids) == 2
    queue.complete(ids[0])
    assert manager.started[-1] == "video" and len(queue.running_ids) == 2


@pytest.mark.parametrize("gate", ["decreased_quota", "other_checking"])
def test_rotation_requires_successor_admission_after_slot_release(tmp_path, monkeypatch, gate):
    queue, manager, ids = setup_queue(tmp_path, 4)
    clock = [0.0]
    monkeypatch.setattr("mediadock.services.task_queue.time", SimpleNamespace(monotonic=lambda: clock[0]))
    queue.pump(); waiting(queue, ids[0])
    if gate == "decreased_quota":
        waiting(queue, ids[1]); waiting(queue, ids[2])
        queue.configure_policy({**RECOMMENDED, "bt": 1})
    profile = queue.get_task(ids[0])["raw_options"]["bt"]["profile"]["generation"]
    for second in range(121):
        clock[0] = second
        queue.observe_bt(ids[0], 1, profile, {"phase": "waiting_peers", "peers": 0, "payload": 0, "payload_upload": 0})
    assert queue.rotate_waiting_bt() == [] and manager.stops == []
    assert ids[0] in queue.running_ids and not queue._yielding


def test_uncertain_pause_holds_slot_and_user_pause_overrides_yield(tmp_path, monkeypatch):
    queue, manager, ids = setup_queue(tmp_path, 2)
    queue.configure_policy({**RECOMMENDED, "bt": 1}, schedule=False)
    clock = [0.0]
    monkeypatch.setattr("mediadock.services.task_queue.time", SimpleNamespace(monotonic=lambda: clock[0]))
    queue.pump(); waiting(queue, ids[0])
    profile = queue.get_task(ids[0])["raw_options"]["bt"]["profile"]["generation"]
    for second in range(121):
        clock[0] = second
        queue.observe_bt(ids[0], 1, profile, {"phase": "waiting_peers", "peers": 0, "payload": 0, "payload_upload": 0})
    assert queue.rotate_waiting_bt() == [ids[0]]
    assert ids[0] in queue.running_ids and manager.started == [ids[0]]
    queue.hold_bt_stop(ids[0])
    assert queue.get_task(ids[0])["error_code"] == "bt_stop_uncertain"
    queue.pause(ids[0])  # Explicit user intent overrides scheduler pause.
    manager.active.remove(ids[0]); queue.process_stopped(ids[0])
    assert queue.get_task(ids[0])["status"] == "paused"
    assert manager.started[-1] == ids[1]
    clock[0] = 1000; queue.rotate_waiting_bt()
    assert queue.get_task(ids[0])["status"] == "paused"


def test_rotation_requires_ack_checkpoint_and_cooldown(tmp_path, monkeypatch):
    queue, manager, ids = setup_queue(tmp_path, 2)
    queue.configure_policy({**RECOMMENDED, "bt": 1}, schedule=False)
    clock = [0.0]
    monkeypatch.setattr("mediadock.services.task_queue.time", SimpleNamespace(monotonic=lambda: clock[0]))
    queue.pump(); waiting(queue, ids[0])
    profile = queue.get_task(ids[0])["raw_options"]["bt"]["profile"]["generation"]
    for second in range(121):
        clock[0] = second
        queue.observe_bt(ids[0], 1, profile, {"phase": "waiting_peers", "peers": 0, "payload": 0, "payload_upload": 0})
    queue.rotate_waiting_bt()
    assert manager.stops == [ids[0]] and manager.started == [ids[0]]
    manager.active.remove(ids[0]); queue.process_stopped(ids[0])
    assert manager.started[-1] == ids[1]
    assert queue.get_task(ids[0])["status"] == "pending"
    assert queue.get_task(ids[0])["wait_reason"] == "等待节点已让位"
    queue.complete(ids[1])
    assert not queue.running_ids
    clock[0] = 240; queue.rotate_waiting_bt()
    assert manager.started == [ids[0], ids[1], ids[0]]
    assert not queue._yield_cooldown
    manager.active.remove(ids[0]); queue.complete(ids[0])
    new = queue.enqueue({"id": "manually-queued", "url": "https://x.org/video"}, start=False)
    clock[0] = 1000; queue.rotate_waiting_bt()
    assert new["id"] not in manager.started


@pytest.mark.parametrize("variant", ["upload", "download", "rollback", "peers", "missing", "gap", "generation", "checking", "blocked", "profile", "no_successor"])
def test_unsafe_rotation_evidence_is_rejected(tmp_path, monkeypatch, variant):
    queue, manager, ids = setup_queue(tmp_path, 1 if variant == "no_successor" else 2)
    queue.configure_policy({**RECOMMENDED, "bt": 1}, schedule=False)
    clock = [0.0]
    monkeypatch.setattr("mediadock.services.task_queue.time", SimpleNamespace(monotonic=lambda: clock[0]))
    queue.pump(); waiting(queue, ids[0])
    profile = queue.get_task(ids[0])["raw_options"]["bt"]["profile"]["generation"]
    for second in range(121):
        clock[0] = second
        sample = {"phase": "waiting_peers", "peers": 0, "payload": 0, "payload_upload": 0}
        if variant == "upload": sample["payload_upload"] = second
        if variant == "download": sample["payload"] = second
        if variant == "rollback": sample["payload"] = 121-second
        if variant == "peers": sample["peers"] = 1
        if variant == "missing": sample.pop("payload_upload")
        if variant == "checking": sample["phase"] = "checking"
        if variant == "gap" and 1 < second < 120: continue
        queue.observe_bt(ids[0], second if variant == "generation" else 1, profile, sample)
    if variant == "blocked": queue.set_scheduling_blocked(True)
    if variant == "profile": manager.reason = "需要确认网络配置"
    assert queue.rotate_waiting_bt() == [] and not manager.stops


def test_legacy_migration_idempotent_and_new_install_recommended(tmp_path):
    path = tmp_path / "settings.json"
    fresh = SettingsService(path)
    assert fresh.load_model().queue == RECOMMENDED
    path.write_text(json.dumps({"concurrent_downloads": 2}), encoding="utf-8")
    old = SettingsService(path)
    assert old.load_model().queue == legacy_policy()
    assert old.load_model().advanced.concurrent_downloads == 2
    old.save_model(old.load_model())
    assert SettingsService(path).load_model().queue == legacy_policy()
    model = old.load_model(); model.queue = dict(RECOMMENDED)
    old.save_model(model)
    assert SettingsService(path).load_model().queue == RECOMMENDED


def test_live_shared_host_stop_failure_never_closes_other_writer(tmp_path):
    owner = BtProcess([], tmp_path)
    owner.process = SimpleNamespace(poll=lambda: None)
    closed = []
    owner.close = lambda: closed.append(True)
    def failed(*_, **__): raise TimeoutError()
    owner.request = failed
    with pytest.raises(BtStopUncertain): owner.stop_converged("task", 1)
    assert not closed


@pytest.mark.parametrize("changes", [{"bt": 9}, {"bt": 8, "file": 8, "video": 1}, {"rotation_seconds": 119}, {"file": True}])
def test_invalid_quotas(changes):
    with pytest.raises(ValueError): validate_policy({**RECOMMENDED, **changes})
