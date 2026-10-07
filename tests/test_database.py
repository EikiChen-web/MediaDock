from __future__ import annotations

import sqlite3

from mediadock.models.enums import SiteType, TaskKind
from mediadock.models.task import DownloadTask
from mediadock.services.database import Database, SCHEMA_VERSION
from mediadock.services.task_queue import TaskQueue


def task(task_id: str = "one", **changes: object) -> dict[str, object]:
    result: dict[str, object] = {
        "id": task_id,
        "url": "https://www.youtube.com/watch?v=abc",
        "site": "youtube",
        "title": "测试 video",
        "status": "pending",
        "output_path": r"D:\下载 目录\测试.mkv",
        "raw_options": {"playlist": False},
    }
    result.update(changes)
    return result


def test_database_creates_versioned_schema(tmp_path) -> None:
    db_path = tmp_path / "state.sqlite"
    database = Database(db_path)

    assert database.schema_version == SCHEMA_VERSION
    with sqlite3.connect(db_path) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert {"tasks", "settings", "download_history", "site_rules"} <= tables


def test_v3_migrates_directly_to_v4_enqueue_order(tmp_path) -> None:
    db_path = tmp_path / "v3-order.db"
    with sqlite3.connect(db_path) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute(
            "CREATE TABLE schema_migrations "
            "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        for version, migration in (
            (1, Database._migration_001),
            (2, Database._migration_002),
            (3, Database._migration_003),
        ):
            migration(connection)
            connection.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                (version, "2026-08-19T00:00:00+00:00"),
            )
        created_at = "2026-08-19T00:00:00+00:00"
        for task_id in ("z-first", "a-second", "m-third"):
            connection.execute(
                "INSERT INTO tasks(id, url, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (
                    task_id,
                    f"https://example.com/{task_id}",
                    created_at,
                    created_at,
                ),
            )
        connection.execute("PRAGMA user_version = 3")

    migrated = Database(db_path)
    assert migrated.schema_version == SCHEMA_VERSION
    with sqlite3.connect(db_path) as connection:
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(tasks)")
        }
    assert "enqueue_seq" in columns
    assert "completed_at" not in columns
    newest = migrated.list_tasks()
    assert [row["id"] for row in newest] == ["m-third", "a-second", "z-first"]
    assert [row["enqueue_seq"] for row in reversed(newest)] == [1, 2, 3]

    restored = TaskQueue(migrated, restore=True)
    assert [row["id"] for row in restored.tasks] == [
        "z-first",
        "a-second",
        "m-third",
    ]


def test_task_round_trip_and_non_destructive_reopen(tmp_path) -> None:
    db_path = tmp_path / "tasks.db"
    first = Database(db_path)
    saved = first.upsert_task(task())

    assert saved["title"] == "测试 video"
    assert saved["output_path"] == r"D:\下载 目录\测试.mkv"
    assert saved["raw_options"] == {"playlist": False}

    # Re-running migrations must retain user tasks.
    reopened = Database(db_path)
    restored = reopened.get_task("one")
    assert restored is not None
    assert restored["url"].startswith("https://www.youtube.com/")


def test_update_settings_history_and_site_rules(tmp_path) -> None:
    database = Database(tmp_path / "all.db")
    database.upsert_task(task(status="downloading"))
    updated = database.update_task("one", progress=35.5, downloaded_bytes=1024)
    assert updated is not None
    assert updated["progress"] == 35.5

    database.set_setting("network", {"proxy": "http://127.0.0.1:7897"})
    assert database.get_setting("network")["proxy"].endswith(":7897")

    database.set_site_rule("Example.COM.", "proxy", "firefox", options={"x": 1})
    rule = database.get_site_rule("example.com")
    assert rule is not None
    assert rule["route_mode"] == "proxy"
    assert rule["options"] == {"x": 1}

    database.add_history(task(status="completed"), metadata={"format": "best"})
    history = database.list_history()
    assert history[0]["title"] == "测试 video"
    assert history[0]["metadata"] == {"format": "best"}


def test_pause_active_tasks_on_exit(tmp_path) -> None:
    database = Database(tmp_path / "exit.db")
    database.upsert_task(task("downloading", status="downloading"))
    database.upsert_task(task("merging", status="merging"))
    database.upsert_task(task("pending", status="pending"))

    assert database.pause_active_tasks() == 2
    assert database.get_task("downloading")["status"] == "paused"
    assert database.get_task("merging")["status"] == "paused"
    assert database.get_task("pending")["status"] == "pending"


def test_typed_task_playlist_fields_survive_restart(tmp_path) -> None:
    database = Database(tmp_path / "typed.db")
    typed = DownloadTask(
        id="typed",
        url="https://www.bilibili.com/video/BV1test",
        site=SiteType.BILIBILI,
        media_title="真实媒体标题",
        thumbnail_url="https://i.example.test/cover.jpg",
        expected_filename=r"D:\视频\预期文件.webm",
        final_filepath=r"D:\视频\真实成品 (1).mkv",
        author="UP 主",
        kind=TaskKind.PLAYLIST,
        current_item=2,
        total_items=8,
        resolution="2160p",
    )
    database.save_task(typed)

    row = Database(database.path).get_task("typed")
    assert row is not None
    restored = DownloadTask.from_dict(row)
    assert restored.author == "UP 主"
    assert restored.kind is TaskKind.PLAYLIST
    assert restored.current_item == 2
    assert restored.total_items == 8
    assert restored.media_title == "真实媒体标题"
    assert restored.thumbnail_url.endswith("cover.jpg")
    assert restored.expected_filename.endswith("预期文件.webm")
    assert restored.final_filepath.endswith("真实成品 (1).mkv")
    assert restored.final_file_path == restored.final_filepath
