from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEventLoop, QTimer, QThread
from PySide6.QtWidgets import QApplication

from mediadock.services.database import Database
from mediadock.services import download_records as records


VIDEO = "AbcDEfg_123"
OTHER = "XyzDEfg_456"


def entry(video=VIDEO, **extra):
    return {"media_id": video, "site": "youtube", "title": "same title", **extra}


def task(video=VIDEO, status="completed", **extra):
    return {"id": "task-" + video, "url": "https://www.youtube.com/watch?v=" + video,
            "site": "youtube", "status": status, **extra}


def query(database, archive, entries=None, tasks=None, enabled=True, cached=None):
    return records._query(entries or [entry()], str(archive), enabled, str(database),
                          tasks or [], cached, threading.Event())[0]


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "records.db")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump_until(qapp, predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.005)
    assert predicate()


@pytest.mark.parametrize("value, expected", [
    (entry(), "youtube:" + VIDEO),
    ({"id": VIDEO, "site": "youtube"}, ""),
    ({"id": "0edc4d1e-1111-1111-1111-111111111111", "site": "youtube"}, ""),
    ({"raw_options": {"metadata": {"media_id": VIDEO, "site": "youtube"}}}, "youtube:" + VIDEO),
    ({"metadata": {"id": VIDEO, "extractor_key": "Youtube"}}, "youtube:" + VIDEO),
    ({"url": "https://youtu.be/" + VIDEO + "?list=RDfoo&index=2"}, "youtube:" + VIDEO),
    ({"url": "https://music.youtube.com/watch?v=" + VIDEO}, "youtube:" + VIDEO),
    ({"url": "https://youtube.com.evil.test/watch?v=" + VIDEO}, ""),
    ({"url": "https://www.youtube.com/playlist?list=" + VIDEO}, ""),
    ({"url": "https://www.youtube.com/watch?v=abc"}, ""),
    (entry(site="bilibili"), ""),
    (entry(site="generic"), ""),
    (task(site="generic", url="https://example.test/video", media_id=VIDEO), ""),
    (task(site="generic", media_id=OTHER), "youtube:" + VIDEO),
    ({"media_id": VIDEO}, "youtube:" + VIDEO),
    ({"site": "generic", "metadata": {"site": "bilibili", "media_id": VIDEO}}, ""),
    ({"title": VIDEO, "output_path": VIDEO}, ""),
])
def test_identity(value, expected):
    assert records.media_identity(value) == expected


def test_active_statuses_and_precedence():
    for status in ("completed", "failed", "cancelled", "skipped"):
        assert records.active_identities([task(status=status)]) == {}
    for status in ("pending", "waiting_network", "paused"):
        assert records.active_identities([task(status=status)]) == {"youtube:" + VIDEO: "queued"}
    assert records.active_identities([task(status="downloading"), task(status="pending")]) == {
        "youtube:" + VIDEO: "active"}


@pytest.mark.parametrize("file_kind, expected", [("exists", "exists"), ("missing", "missing"), ("unlocated", "unlocated")])
def test_archive_and_file_states_are_independent(db, tmp_path, file_kind, expected):
    archive = tmp_path / "archive.txt"
    archive.write_text("youtube " + VIDEO + "\n", encoding="utf-8")
    path = tmp_path / "video.mkv"
    if file_kind == "exists":
        path.write_bytes(b"synthetic test file")
    if file_kind != "unlocated":
        db.upsert_task(task(final_filepath=str(path)))
    before_archive = archive.read_bytes()
    before_db = db.path.read_bytes()
    record = query(db.path, archive)["records"]["youtube:" + VIDEO]
    assert record["archive"] == "hit"
    assert record["file"] == expected
    assert record["recorded"] and record["known"]
    assert archive.read_bytes() == before_archive
    assert db.path.read_bytes() == before_db


def test_history_success_and_failures_do_not_cross_identity(db, tmp_path):
    db.upsert_task(task(title="same title"))
    db.upsert_task(task(OTHER, "failed", title="same title"))
    snapshot = query(db.path, tmp_path / "missing.txt", [entry(playlist_id="one"), entry(playlist_id="two"), entry(OTHER)])
    assert len(snapshot["records"]) == 2
    assert snapshot["records"]["youtube:" + VIDEO]["history"] == "success"
    other = snapshot["records"]["youtube:" + OTHER]
    assert other["history"] == "none" and not other["recorded"] and other["known"]
    db.update_task("task-" + OTHER, status="cancelled")
    assert not query(db.path, tmp_path / "missing.txt", [entry(OTHER)])["records"]["youtube:" + OTHER]["recorded"]


def test_history_survives_deleted_task_and_any_available_copy_wins(db, tmp_path):
    good = tmp_path / "good.mkv"
    good.write_bytes(b"test")
    db.upsert_task(task(final_filepath=str(tmp_path / "gone.mkv")))
    db.add_history(task(final_filepath=str(good)))
    db.delete_task("task-" + VIDEO)
    db.upsert_task(task(final_filepath=str(tmp_path / "gone.mkv")))
    record = query(db.path, tmp_path / "archive.txt")["records"]["youtube:" + VIDEO]
    assert record["history"] == "success" and record["file"] == "exists"


def test_history_output_directory_is_not_a_missing_media_file(db, tmp_path):
    record = task(output_path=str(tmp_path / "not-created-directory"))
    db.upsert_task(record)
    db.add_history(record)
    snapshot = query(db.path, tmp_path / "archive")
    assert snapshot["records"]["youtube:" + VIDEO]["file"] == "unlocated"
    db.delete_task(record["id"])
    snapshot = query(db.path, tmp_path / "archive")
    assert snapshot["records"]["youtube:" + VIDEO]["file"] == "unlocated"


@pytest.mark.parametrize("contents", ["bad line with spaces\n", "youtube invalid\n", "youtube\n", "youtube " + VIDEO + "\x00\n"])
def test_malformed_archive_is_unknown_not_empty(db, tmp_path, contents):
    archive = tmp_path / "bad.txt"
    archive.write_text(contents, encoding="utf-8")
    before = archive.read_bytes()
    snapshot = query(db.path, archive)
    record = snapshot["records"]["youtube:" + VIDEO]
    assert snapshot["archive_state"] == "unreadable"
    assert record["archive"] == "unreadable" and not record["known"]
    assert archive.read_bytes() == before


def test_missing_and_disabled_never_create_archive_or_database(db, tmp_path):
    archive = tmp_path / "absent.txt"
    snapshot = query(db.path, archive)
    assert snapshot["archive_state"] == "missing"
    assert snapshot["records"]["youtube:" + VIDEO]["known"]
    snapshot = query(db.path, archive, enabled=False)
    assert snapshot["archive_state"] == "disabled"
    assert not archive.exists()
    absent_db = tmp_path / "absent.db"
    snapshot = query(absent_db, archive, enabled=False)
    assert not absent_db.exists()
    assert snapshot["records"]["youtube:" + VIDEO]["history"] == "unknown"
    assert not snapshot["records"]["youtube:" + VIDEO]["known"]


def test_permission_failure_is_sanitized(db, tmp_path, monkeypatch):
    def denied(path):
        raise PermissionError("secret-token C:/Users/private/archive")
    monkeypatch.setattr(records, "_signature", denied)
    snapshot = query(db.path, tmp_path / "archive")
    assert snapshot["archive_state"] == "unreadable"
    assert "secret-token" not in str(snapshot)
    assert not snapshot["records"]["youtube:" + VIDEO]["known"]


def test_changing_archive_retries_bounded_preserves_positive_cache(db, tmp_path, monkeypatch):
    archive = tmp_path / "archive.txt"
    archive.write_text("youtube " + OTHER + "\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(records, "_signature", lambda path: calls.append(path) or len(calls))
    snapshot = query(db.path, archive, [entry(), entry(OTHER)], cached=frozenset({"youtube:" + VIDEO}))
    assert len(calls) == 4
    assert snapshot["archive_state"] == "updating"
    assert snapshot["records"]["youtube:" + VIDEO]["recorded"]
    assert not snapshot["records"]["youtube:" + OTHER]["known"]
    assert not snapshot["records"]["youtube:" + OTHER]["recorded"]


def test_archive_disappears_during_read_preserves_cache(db, tmp_path, monkeypatch):
    archive = tmp_path / "archive.txt"
    archive.write_text("youtube " + OTHER + "\n", encoding="utf-8")
    calls = []
    def signature(path):
        calls.append(path)
        if len(calls) > 1:
            raise FileNotFoundError()
        return (1,)
    monkeypatch.setattr(records, "_signature", signature)
    snapshot = query(db.path, archive, [entry(), entry(OTHER)], cached=frozenset({"youtube:" + VIDEO}))
    assert len(calls) == 3
    assert snapshot["archive_state"] == "updating"
    assert snapshot["records"]["youtube:" + VIDEO]["recorded"]
    assert not snapshot["records"]["youtube:" + OTHER]["known"]


def test_corrupt_history_and_read_failure_are_unknown(db, tmp_path, monkeypatch):
    db.add_history(task(id=None))
    with sqlite3.connect(db.path) as connection:
        connection.execute("UPDATE download_history SET metadata_json = 'broken'")
    snapshot = query(db.path, tmp_path / "archive.txt")
    assert snapshot["records"]["youtube:" + VIDEO]["history"] == "unknown"
    assert not snapshot["records"]["youtube:" + VIDEO]["known"]
    def denied(*args):
        raise PermissionError("password=secret")
    monkeypatch.setattr(Database, "query_download_records", denied)
    snapshot = query(db.path, tmp_path / "archive.txt", tasks=[task()])
    assert snapshot["records"]["youtube:" + VIDEO]["recorded"]
    assert "secret" not in str(snapshot)


def test_501_entries_one_archive_open_one_batch_select(db, tmp_path, monkeypatch):
    entries = [entry(f"V{n:010d}") for n in range(501)]
    db.upsert_task(task("V0000000000"))
    db.upsert_task(task(OTHER))
    archive = tmp_path / "archive"
    archive.write_text("youtube V0000000001\n", encoding="utf-8")
    queries, opens = [], []
    original_connect, original_open = sqlite3.connect, Path.open
    def connect(*args, **kwargs):
        connection = original_connect(*args, **kwargs)
        connection.set_trace_callback(queries.append)
        return connection
    def opened(path, *args, **kwargs):
        opens.append(path)
        return original_open(path, *args, **kwargs)
    monkeypatch.setattr(sqlite3, "connect", connect)
    monkeypatch.setattr(Path, "open", opened)
    snapshot = query(db.path, archive, entries)
    assert len(snapshot["records"]) == 501
    assert len(queries) == 1 and "WITH wanted" in queries[0]
    assert opens == [archive]
    assert set(Database.query_download_records(db.path, {"youtube:V0000000000"})[0]) == {"identity", "path", "path_kind"}


def test_legacy_url_and_metadata_repository_projection(db):
    db.upsert_task(task(url="https://youtu.be/" + VIDEO + "?list=RDmix"))
    db.upsert_task(task(OTHER, url="https://www.youtube.com/", raw_options={"metadata": {"media_id": OTHER, "site": "youtube"}}))
    result = Database.query_download_records(db.path, {"youtube:" + VIDEO, "youtube:" + OTHER})
    assert {r["identity"] for r in result} == {"youtube:" + VIDEO, "youtube:" + OTHER}


def test_file_errors_and_directory_are_not_missing(tmp_path, monkeypatch):
    assert records._file_state(str(tmp_path)) == "unlocated"
    assert records._file_state("https://host/private") == "unlocated"
    def denied(path):
        raise PermissionError("denied")
    monkeypatch.setattr(records.os, "stat", denied)
    assert records._file_state(str(tmp_path / "x")) == "inaccessible"
    def offline(path):
        raise FileNotFoundError("offline")
    monkeypatch.setattr(records.os, "stat", offline)
    assert records._file_state(r"\\offline\share\video.mkv") == "inaccessible"


@pytest.mark.skipif(os.name != "nt", reason="Windows mapped drive classification")
@pytest.mark.parametrize("drive_type, expected", [(4, "inaccessible"), (0, "inaccessible"), (1, "inaccessible"), (3, "missing")])
def test_mapped_drive_missing_is_not_proved_by_accessible_root(monkeypatch, drive_type, expected):
    checked = []
    def drive_type_for(root):
        assert root == "Z:\\"
        return drive_type
    def fake_stat(path):
        checked.append(str(path))
        if str(path) == "Z:\\":
            return object()  # Root accessibility does not prove a remote file is missing.
        raise FileNotFoundError()
    monkeypatch.setattr(records.ctypes.windll.kernel32, "GetDriveTypeW", drive_type_for)
    monkeypatch.setattr(records.os, "stat", fake_stat)
    assert records._file_state(r"Z:\offline\video.mkv") == expected
    if drive_type != 3:
        assert checked == [r"Z:\offline\video.mkv"]


def test_generic_id_does_not_match_success_history_without_youtube_url(db):
    db.upsert_task(task(site="generic", url="https://example.test/video",
                        raw_options={"metadata": {"media_id": VIDEO}}))
    assert Database.query_download_records(db.path, {"youtube:" + VIDEO}) == []


def test_async_stale_generation_close_and_owner_thread(qapp, tmp_path, db, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    original = records._query
    def blocked(entries, *args):
        if entries[0]["media_id"] == VIDEO:
            entered.set()
            release.wait(3)
        return original(entries, *args)
    monkeypatch.setattr(records, "_query", blocked)
    service = records.DownloadRecordService()
    received = []
    service.completed.connect(lambda generation, data: received.append((generation, data, QThread.currentThread())))
    try:
        service.refresh(1, [entry()], "", False, str(db.path), [])
        pump_until(qapp, entered.is_set)
        service.refresh(2, [entry(OTHER)], "", False, str(db.path), [])
        pump_until(qapp, lambda: bool(received))
        assert received[0][0] == 2 and received[0][2] == service.thread()
        assert set(received[0][1]["records"]) == {"youtube:" + OTHER}
        service.refresh(3, [entry()], "", False, str(db.path), [])
        service.close()
        release.set()
        loop = QEventLoop()
        QTimer.singleShot(100, loop.quit)
        loop.exec()
        assert len(received) == 1
    finally:
        release.set()
        service.close()


def test_refresh_invalidates_file_and_archive_results(qapp, db, tmp_path):
    service = records.DownloadRecordService()
    received = []
    service.completed.connect(lambda generation, data: received.append(data))
    archive = tmp_path / "archive"
    archive.write_text("", encoding="utf-8")
    try:
        service.refresh(1, [entry()], str(archive), True, str(db.path), [])
        pump_until(qapp, lambda: len(received) == 1)
        assert not received[0]["records"]["youtube:" + VIDEO]["recorded"]
        archive.write_text("youtube " + VIDEO + "\n", encoding="utf-8")
        service.refresh(2, [entry()], str(archive), True, str(db.path), [])
        pump_until(qapp, lambda: len(received) == 2)
        assert received[1]["records"]["youtube:" + VIDEO]["recorded"]
        service.invalidate()
        assert not service._cache
    finally:
        service.close()


def test_query_timeout_is_bounded_and_disabled_does_not_reuse_hits(qapp, db, monkeypatch):
    release = threading.Event()
    def blocked(*args):
        release.wait(2)
        raise TimeoutError()
    monkeypatch.setattr(records, "_query", blocked)
    service = records.DownloadRecordService()
    received = []
    service.completed.connect(lambda generation, data: received.append(data))
    try:
        service._cache["archive"] = frozenset({"youtube:" + VIDEO})
        service.refresh(1, [entry()], "archive", False, str(db.path), [])
        pending = list(service._pending)
        pending[3] -= 6  # Exercise the real deadline without a five-second test sleep.
        service._pending = tuple(pending)
        pump_until(qapp, lambda: bool(received))
        record = received[0]["records"]["youtube:" + VIDEO]
        assert record["archive"] == "disabled" and not record["known"]
        assert not record["recorded"]
    finally:
        release.set()
        service.close()


def test_invalidate_can_retain_archive_evidence_across_unstable_refresh(qapp, db, tmp_path, monkeypatch):
    archive = tmp_path / "archive"
    archive.write_text("youtube " + VIDEO + "\n", encoding="utf-8")
    service = records.DownloadRecordService()
    received = []
    service.completed.connect(lambda generation, data: received.append((generation, data)))
    try:
        service.refresh(1, [entry(), entry(OTHER)], str(archive), True, str(db.path), [])
        pump_until(qapp, lambda: len(received) == 1)
        service.refresh(2, [entry()], str(archive), True, str(db.path), [])
        service.invalidate(clear_cache=False)
        assert service._pending is None and not service._timer.isActive()
        assert service._cache[str(archive)] == frozenset({"youtube:" + VIDEO})
        signatures = []
        monkeypatch.setattr(records, "_signature", lambda path: signatures.append(path) or len(signatures))
        service.refresh(3, [entry(), entry(OTHER)], str(archive), True, str(db.path), [])
        pump_until(qapp, lambda: len(received) == 2)
        assert [generation for generation, _ in received] == [1, 3]
        snapshot = received[-1][1]
        assert snapshot["archive_state"] == "updating"
        assert snapshot["records"]["youtube:" + VIDEO]["recorded"]
        assert not snapshot["records"]["youtube:" + OTHER]["known"]
        service.invalidate()
        assert service._cache == {}
    finally:
        service.close()


def test_workers_retire_and_restart_without_replacing_blocked_workers(qapp):
    pool = records._BoundedWorkers(2, 4, idle_timeout=0.03)
    assert pool.submit(lambda: 7).result(timeout=1) == 7
    pump_until(qapp, lambda: not pool._threads)
    assert pool.submit(lambda: 8).result(timeout=1) == 8
    pump_until(qapp, lambda: not pool._threads)
    release = threading.Event()
    started = threading.Barrier(3)
    def blocked():
        started.wait(timeout=1)
        release.wait(2)
    jobs = [pool.submit(blocked) for _ in range(2)]
    try:
        started.wait(timeout=1)
        original = set(pool._threads)
        for _ in range(20):
            pool.submit(lambda: 1).cancel()
        time.sleep(0.06)  # Past idle timeout; blocked workers must still occupy slots.
        assert pool._threads == original and len(original) == 2
    finally:
        release.set()
        for job in jobs:
            job.result(timeout=1)
    pump_until(qapp, lambda: not pool._threads)


def test_blocked_file_checks_have_deadline_and_fixed_concurrency(db, tmp_path, monkeypatch):
    release = threading.Event()
    running = []
    def blocked(path):
        running.append(threading.current_thread())
        release.wait(4)
        return "exists"
    monkeypatch.setattr(records, "_file_state", blocked)
    for n in range(8):
        db.upsert_task(task(f"V{n:010d}", final_filepath=str(tmp_path / str(n))))
    try:
        started = time.monotonic()
        snapshot = query(db.path, "", [entry(f"V{n:010d}") for n in range(8)], enabled=False)
        assert time.monotonic() - started < 3
        assert len(running) <= 4
        assert all(thread.daemon for thread in running)
        assert all(r["file"] == "inaccessible" for r in snapshot["records"].values())
    finally:
        release.set()
