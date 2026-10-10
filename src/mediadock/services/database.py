"""SQLite persistence for MediaDock.

The service deliberately exposes plain dictionaries.  This keeps the storage
layer independent from the Qt models and also makes schema migrations possible
without coupling them to a particular version of a dataclass.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from enum import Enum
import json
from pathlib import Path
import sqlite3
import threading
from typing import Any
from mediadock.core.queue_identity import task_identity
from mediadock.core.recovery_intent import EXIT_INTENT, recoverable_exit


SCHEMA_VERSION = 5


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json_default(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    if is_dataclass(value):
        return asdict(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _normalise_value(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    return value


TASK_COLUMNS = (
    "id",
    "enqueue_seq",
    "engine",
    "queue_kind",
    "url",
    "site",
    "title",
    "media_title",
    "thumbnail",
    "thumbnail_url",
    "author",
    "status",
    "progress",
    "downloaded_bytes",
    "total_bytes",
    "speed",
    "eta",
    "output_path",
    "final_file_path",
    "expected_filename",
    "final_filepath",
    "quality",
    "container",
    "proxy_mode",
    "cookie_mode",
    "cookie_file",
    "kind",
    "current_item",
    "total_items",
    "resolution",
    "created_at",
    "updated_at",
    "error_code",
    "error_message",
    "raw_options_json",
)


class Database:
    """Thread-safe, migration-aware SQLite repository.

    A short-lived connection is used per operation.  QProcess callbacks and UI
    actions can therefore persist from different threads without violating
    sqlite3's connection affinity rule.
    """

    def __init__(self, path: str | Path, *, timeout: float = 10.0) -> None:
        self.path = Path(path).expanduser()
        self.timeout = timeout
        self._migration_lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.migrate()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.path,
            timeout=self.timeout,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        # WAL substantially reduces contention between UI reads and worker writes.
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    @contextmanager
    def connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def close(self) -> None:
        """Compatibility no-op; operations do not keep connections open."""

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def migrate(self) -> None:
        """Apply all missing migrations without replacing existing tables."""

        with self._migration_lock, self.connection(write=True) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL
                )
                """
            )
            applied = {
                int(row["version"])
                for row in connection.execute("SELECT version FROM schema_migrations")
            }
            migrations = {
                1: self._migration_001,
                2: self._migration_002,
                3: self._migration_003,
                4: self._migration_004,
                5: self._migration_005,
            }
            for version in sorted(migrations):
                if version in applied:
                    continue
                migrations[version](connection)
                connection.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                    (version, _utc_now()),
                )
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    @staticmethod
    def _migration_001(connection: sqlite3.Connection) -> None:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                url TEXT NOT NULL,
                site TEXT NOT NULL DEFAULT 'generic',
                title TEXT NOT NULL DEFAULT '',
                thumbnail TEXT NOT NULL DEFAULT '',
                author TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                progress REAL NOT NULL DEFAULT 0,
                downloaded_bytes INTEGER NOT NULL DEFAULT 0,
                total_bytes INTEGER,
                speed REAL,
                eta INTEGER,
                output_path TEXT NOT NULL DEFAULT '',
                final_file_path TEXT NOT NULL DEFAULT '',
                quality TEXT NOT NULL DEFAULT 'original',
                container TEXT NOT NULL DEFAULT 'mkv',
                proxy_mode TEXT NOT NULL DEFAULT 'auto',
                cookie_mode TEXT NOT NULL DEFAULT 'default',
                cookie_file TEXT NOT NULL DEFAULT '',
                kind TEXT NOT NULL DEFAULT 'single',
                current_item INTEGER,
                total_items INTEGER,
                resolution TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                error_code TEXT,
                error_message TEXT,
                raw_options_json TEXT NOT NULL DEFAULT '{}'
            );

            CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
            CREATE INDEX IF NOT EXISTS idx_tasks_created_at ON tasks(created_at);

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS download_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT,
                url TEXT NOT NULL,
                site TEXT NOT NULL DEFAULT 'generic',
                title TEXT NOT NULL DEFAULT '',
                output_path TEXT NOT NULL DEFAULT '',
                completed_at TEXT NOT NULL,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE SET NULL
            );

            CREATE INDEX IF NOT EXISTS idx_history_task_id
                ON download_history(task_id);
            CREATE INDEX IF NOT EXISTS idx_history_completed_at
                ON download_history(completed_at);

            CREATE TABLE IF NOT EXISTS site_rules (
                domain TEXT PRIMARY KEY,
                route_mode TEXT NOT NULL DEFAULT 'auto',
                cookie_mode TEXT NOT NULL DEFAULT 'default',
                options_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL
            );
            """
        )

    @staticmethod
    def _migration_002(connection: sqlite3.Connection) -> None:
        """Retain analysis/playlist fields introduced after the first schema."""

        existing = {
            str(row["name"])
            for row in connection.execute("PRAGMA table_info(tasks)").fetchall()
        }
        additions = {
            "author": "TEXT NOT NULL DEFAULT ''",
            "final_file_path": "TEXT NOT NULL DEFAULT ''",
            "cookie_file": "TEXT NOT NULL DEFAULT ''",
            "kind": "TEXT NOT NULL DEFAULT 'single'",
            "current_item": "INTEGER",
            "total_items": "INTEGER",
            "resolution": "TEXT NOT NULL DEFAULT ''",
        }
        for column, declaration in additions.items():
            if column not in existing:
                connection.execute(
                    f"ALTER TABLE tasks ADD COLUMN {column} {declaration}"
                )

    @staticmethod
    def _migration_003(connection: sqlite3.Connection) -> None:
        """Persist explicit display metadata and yt-dlp's two path stages."""

        existing = {
            str(row["name"])
            for row in connection.execute("PRAGMA table_info(tasks)").fetchall()
        }
        additions = {
            "media_title": "TEXT NOT NULL DEFAULT ''",
            "thumbnail_url": "TEXT NOT NULL DEFAULT ''",
            "expected_filename": "TEXT NOT NULL DEFAULT ''",
            "final_filepath": "TEXT NOT NULL DEFAULT ''",
        }
        for column, declaration in additions.items():
            if column not in existing:
                connection.execute(
                    f"ALTER TABLE tasks ADD COLUMN {column} {declaration}"
                )
        connection.execute(
            "UPDATE tasks SET media_title = title "
            "WHERE media_title = '' AND title <> ''"
        )
        connection.execute(
            "UPDATE tasks SET thumbnail_url = thumbnail "
            "WHERE thumbnail_url = '' AND thumbnail <> ''"
        )
        connection.execute(
            "UPDATE tasks SET final_filepath = final_file_path "
            "WHERE final_filepath = '' AND final_file_path <> ''"
        )

    @staticmethod
    def _migration_004(connection: sqlite3.Connection) -> None:
        """Persist the immutable queue insertion order used by UI and FIFO."""

        existing = {
            str(row["name"])
            for row in connection.execute("PRAGMA table_info(tasks)").fetchall()
        }
        if "enqueue_seq" not in existing:
            connection.execute("ALTER TABLE tasks ADD COLUMN enqueue_seq INTEGER")
        connection.execute(
            "UPDATE tasks SET enqueue_seq = rowid WHERE enqueue_seq IS NULL"
        )
        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_enqueue_seq "
            "ON tasks(enqueue_seq)"
        )

    @staticmethod
    def _migration_005(connection: sqlite3.Connection) -> None:
        existing = {row["name"] for row in connection.execute("PRAGMA table_info(tasks)")}
        for column in ("engine", "queue_kind"):
            if column not in existing:
                connection.execute(f"ALTER TABLE tasks ADD COLUMN {column} TEXT")
        for row in connection.execute("SELECT id, raw_options_json, engine, queue_kind FROM tasks"):
            engine, kind = task_identity(dict(row))
            connection.execute("UPDATE tasks SET engine = ?, queue_kind = ? WHERE id = ?",
                               (engine, kind, row["id"]))

    @property
    def schema_version(self) -> int:
        with self.connection() as connection:
            row = connection.execute("PRAGMA user_version").fetchone()
            return int(row[0]) if row else 0

    @staticmethod
    def _object_to_mapping(task: Mapping[str, Any] | Any) -> dict[str, Any]:
        if isinstance(task, Mapping):
            return dict(task)
        if is_dataclass(task):
            return asdict(task)
        if hasattr(task, "to_dict"):
            data = task.to_dict()
            if isinstance(data, Mapping):
                return dict(data)
        if hasattr(task, "__dict__"):
            return {
                key: value
                for key, value in vars(task).items()
                if not key.startswith("_")
            }
        raise TypeError("task must be a mapping, dataclass, or object with to_dict()")

    @classmethod
    def _task_record(cls, task: Mapping[str, Any] | Any) -> dict[str, Any]:
        source = cls._object_to_mapping(task)
        now = _utc_now()
        if not source.get("id"):
            raise ValueError("task.id is required")
        if not source.get("url"):
            raise ValueError("task.url is required")

        raw_options_value = source.get(
            "raw_options_json", source.get("raw_options", {})
        )
        if isinstance(raw_options_value, str):
            try:
                raw_options_mapping = json.loads(raw_options_value)
            except (TypeError, json.JSONDecodeError):
                raw_options_mapping = {}
        else:
            raw_options_mapping = raw_options_value
        if not isinstance(raw_options_mapping, Mapping):
            raw_options_mapping = {}
        raw_options_mapping = dict(raw_options_mapping)
        for key in ("playlist_id", "playlist_index"):
            if source.get(key) is not None:
                raw_options_mapping.setdefault(key, source[key])
        raw_options = json.dumps(
            raw_options_mapping, ensure_ascii=False, default=_json_default
        )

        defaults: dict[str, Any] = {
            "enqueue_seq": None,
            "site": "generic",
            "title": "",
            "media_title": "",
            "thumbnail": "",
            "thumbnail_url": "",
            "author": "",
            "status": "pending",
            "progress": 0.0,
            "downloaded_bytes": 0,
            "total_bytes": None,
            "speed": None,
            "eta": None,
            "output_path": "",
            "final_file_path": "",
            "expected_filename": "",
            "final_filepath": "",
            "quality": "original",
            "container": "mkv",
            "proxy_mode": "auto",
            "cookie_mode": "default",
            "cookie_file": "",
            "kind": "single",
            "current_item": None,
            "total_items": None,
            "resolution": "",
            "created_at": now,
            "updated_at": now,
            "error_code": None,
            "error_message": None,
        }
        record = {**defaults, **{k: v for k, v in source.items() if k in TASK_COLUMNS}}
        record["id"] = str(source["id"])
        record["url"] = str(source["url"])
        record["raw_options_json"] = raw_options
        record["engine"], record["queue_kind"] = task_identity({**source, "raw_options": raw_options_mapping})
        record["media_title"] = str(
            source.get("media_title") or source.get("title") or ""
        )
        record["title"] = str(source.get("title") or record["media_title"])
        record["thumbnail_url"] = str(
            source.get("thumbnail_url") or source.get("thumbnail") or ""
        )
        record["thumbnail"] = str(
            source.get("thumbnail") or record["thumbnail_url"]
        )
        record["expected_filename"] = str(
            source.get("expected_filename") or source.get("filename") or ""
        )
        record["final_filepath"] = str(
            source.get("final_filepath") or source.get("final_file_path") or ""
        )
        record["final_file_path"] = str(
            source.get("final_file_path") or record["final_filepath"]
        )
        for key, fallback in {
            "site": "generic",
            "title": "",
            "media_title": "",
            "thumbnail": "",
            "thumbnail_url": "",
            "author": "",
            "status": "pending",
            "output_path": "",
            "final_file_path": "",
            "expected_filename": "",
            "final_filepath": "",
            "quality": "original",
            "container": "mkv",
            "proxy_mode": "auto",
            "cookie_mode": "default",
            "cookie_file": "",
            "kind": "single",
            "resolution": "",
        }.items():
            if record.get(key) is None:
                record[key] = fallback
        record["updated_at"] = source.get("updated_at") or now
        record["created_at"] = source.get("created_at") or now
        return {key: _normalise_value(record.get(key)) for key in TASK_COLUMNS}

    @staticmethod
    def _decode_task(row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        try:
            result["raw_options"] = json.loads(result["raw_options_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            result["raw_options"] = {}
        raw_options = result["raw_options"]
        context = raw_options.get("playlist_context") if isinstance(raw_options, Mapping) else {}
        if not isinstance(context, Mapping):
            context = {}
        if isinstance(raw_options, Mapping):
            if raw_options.get("playlist_id") is not None:
                result["playlist_id"] = str(raw_options.get("playlist_id") or "")
            elif context.get("playlist_id") is not None:
                result["playlist_id"] = str(context.get("playlist_id") or "")
            if raw_options.get("playlist_index") is not None:
                result["playlist_index"] = raw_options.get("playlist_index")
        return result

    def upsert_task(self, task: Mapping[str, Any] | Any, *,
                    before_commit: Callable[[dict[str, Any]], Any] | None = None) -> dict[str, Any]:
        record = self._task_record(task)
        placeholders = ", ".join("?" for _ in TASK_COLUMNS)
        updates = ", ".join(
            f"{column}=excluded.{column}"
            for column in TASK_COLUMNS
            if column not in {"id", "created_at", "enqueue_seq"}
        )
        sql = (
            f"INSERT INTO tasks ({', '.join(TASK_COLUMNS)}) VALUES ({placeholders}) "
            f"ON CONFLICT(id) DO UPDATE SET {updates}"
        )
        with self.connection(write=True) as connection:
            existing = connection.execute(
                "SELECT enqueue_seq FROM tasks WHERE id = ?", (record["id"],)
            ).fetchone()
            if existing is not None and existing["enqueue_seq"] is not None:
                record["enqueue_seq"] = int(existing["enqueue_seq"])
            else:
                row = connection.execute(
                    "SELECT COALESCE(MAX(enqueue_seq), 0) + 1 AS next_seq FROM tasks"
                ).fetchone()
                record["enqueue_seq"] = int(row["next_seq"] if row else 1)
            connection.execute(sql, tuple(record[column] for column in TASK_COLUMNS))
            saved = self._decode_task(connection.execute(
                "SELECT * FROM tasks WHERE id = ?", (record["id"],)).fetchone())
            assert saved is not None
            if before_commit is not None:
                before_commit(saved)
        return saved

    # Common service naming used by callers and older prototypes.
    save_task = upsert_task

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT * FROM tasks WHERE id = ?", (str(task_id),)
            ).fetchone()
        return self._decode_task(row) if row else None

    def list_tasks(
        self,
        statuses: Iterable[str | Enum] | None = None,
    ) -> list[dict[str, Any]]:
        parameters: list[Any] = []
        sql = "SELECT * FROM tasks"
        if statuses is not None:
            normalised = [_normalise_value(status) for status in statuses]
            if not normalised:
                return []
            sql += " WHERE status IN (" + ", ".join("?" for _ in normalised) + ")"
            parameters.extend(normalised)
        sql += " ORDER BY created_at DESC, enqueue_seq DESC, id DESC"
        with self.connection() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        return [self._decode_task(row) for row in rows]

    def update_task(self, task_id: str, **changes: Any) -> dict[str, Any] | None:
        if not changes:
            return self.get_task(task_id)
        aliases = {"raw_options": "raw_options_json"}
        clean: dict[str, Any] = {}
        for key, value in changes.items():
            key = aliases.get(key, key)
            if key not in TASK_COLUMNS or key in {"id", "created_at", "enqueue_seq"}:
                raise ValueError(f"Unsupported task field: {key}")
            if key == "raw_options_json" and not isinstance(value, str):
                value = json.dumps(
                    value or {}, ensure_ascii=False, default=_json_default
                )
            clean[key] = _normalise_value(value)
        clean["updated_at"] = _utc_now()
        assignments = ", ".join(f"{key} = ?" for key in clean)
        with self.connection(write=True) as connection:
            cursor = connection.execute(
                f"UPDATE tasks SET {assignments} WHERE id = ?",
                (*clean.values(), str(task_id)),
            )
        if cursor.rowcount == 0:
            return None
        return self.get_task(task_id)

    def delete_task(self, task_id: str) -> bool:
        with self.connection(write=True) as connection:
            cursor = connection.execute(
                "DELETE FROM tasks WHERE id = ?", (str(task_id),)
            )
        return cursor.rowcount > 0

    def pause_active_tasks(self) -> int:
        """Persist a crash/exit-safe state for processes that cannot survive exit."""

        now = _utc_now()
        with self.connection(write=True) as connection:
            cursor = connection.execute(
                """
                UPDATE tasks SET status = 'paused', updated_at = ?
                WHERE status IN ('analyzing', 'downloading', 'merging')
                """,
                (now,),
            )
        return cursor.rowcount

    def confirm_normal_exit(self, token: str, *, expected_ids=None) -> int:
        """Commit interruption admission only after all engine owners are closed.

        One transaction confirms only this exit's task-bound, positively stopped
        rows. Manual pauses, uncertain stops and terminal results never qualify.
        """
        changed = 0
        with self.connection(write=True) as connection:
            rows = connection.execute("SELECT * FROM tasks WHERE status = 'paused'").fetchall()
            tasks = [self._decode_task(row) for row in rows]
            if expected_ids is not None:
                present = {task['id'] for task in tasks
                    if recoverable_exit(task, token=token, confirmed=False)
                    or recoverable_exit(task, token=token, confirmed=True)}
                if present != set(expected_ids):
                    raise RuntimeError('Normal-exit checkpoint task set does not match stopped owners')
            for task in tasks:
                if not recoverable_exit(task, token=token, confirmed=False):
                    continue
                options = task["raw_options"]
                options[EXIT_INTENT]["confirmed"] = True
                connection.execute("UPDATE tasks SET raw_options_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(options, ensure_ascii=False), _utc_now(), task["id"]))
                changed += 1
        return changed

    def set_setting(self, key: str, value: Any) -> None:
        payload = json.dumps(value, ensure_ascii=False, default=_json_default)
        with self.connection(write=True) as connection:
            connection.execute(
                """
                INSERT INTO settings(key, value_json, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json=excluded.value_json,
                    updated_at=excluded.updated_at
                """,
                (key, payload, _utc_now()),
            )

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT value_json FROM settings WHERE key = ?", (key,)
            ).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value_json"])
        except (TypeError, json.JSONDecodeError):
            return default

    def load_settings(self) -> dict[str, Any]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT key, value_json FROM settings ORDER BY key"
            ).fetchall()
        result: dict[str, Any] = {}
        for row in rows:
            try:
                result[row["key"]] = json.loads(row["value_json"])
            except (TypeError, json.JSONDecodeError):
                continue
        return result

    def add_history(
        self,
        task: Mapping[str, Any] | Any,
        *,
        metadata: Mapping[str, Any] | None = None,
    ) -> int:
        source = self._object_to_mapping(task)
        metadata_payload = json.dumps(
            metadata or source.get("raw_options") or {},
            ensure_ascii=False,
            default=_json_default,
        )
        with self.connection(write=True) as connection:
            cursor = connection.execute(
                """
                INSERT INTO download_history(
                    task_id, url, site, title, output_path, completed_at,
                    metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(source["id"]) if source.get("id") is not None else None,
                    str(source.get("url", "")),
                    _normalise_value(source.get("site", "generic")),
                    str(source.get("media_title") or source.get("title", "")),
                    str(
                        source.get("final_filepath")
                        or source.get("final_file_path")
                        or source.get("output_path", "")
                    ),
                    source.get("completed_at") or _utc_now(),
                    metadata_payload,
                ),
            )
            history_id = int(cursor.lastrowid)
        return history_id

    def list_history(self, *, limit: int = 100) -> list[dict[str, Any]]:
        safe_limit = max(0, int(limit))
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM download_history
                ORDER BY completed_at DESC, id DESC LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["metadata"] = json.loads(item["metadata_json"] or "{}")
            except (TypeError, json.JSONDecodeError):
                item["metadata"] = {}
            result.append(item)
        return result

    @staticmethod
    def query_download_records(
        path: str | Path, identities: Iterable[str], *, timeout: float = 1.0
    ) -> list[dict[str, str]]:
        """Read only relevant successful records, without constructing/migrating a DB.

        Legacy IDs live in JSON or URLs, so a deterministic SQL function performs
        the identity projection. One SELECT filters both tables in SQLite; no
        per-entry queries or complete table fetches cross the repository boundary.
        Exceptions deliberately propagate: an unreadable DB is not empty history.
        """
        from mediadock.services.download_records import media_identity

        wanted = sorted(set(identities) - {""})
        if not wanted:
            return []

        def identity(site: str, url: str, metadata: str) -> str:
            try:
                options = json.loads(metadata or "{}")
            except (ValueError, TypeError):
                options = {}
            return media_identity({"site": site, "url": url, "raw_options": options})

        def successful(metadata: str) -> bool:
            # Corruption must fail the read, not masquerade as no history.
            value = json.loads(metadata or "{}")
            if not isinstance(value, dict):
                raise ValueError("invalid history metadata")
            return value.get("status", "completed") == "completed"

        uri = Path(path).absolute().as_uri() + "?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=timeout)
        try:
            connection.row_factory = sqlite3.Row
            connection.create_function("record_identity", 3, identity, deterministic=True)
            connection.create_function("record_success", 1, successful, deterministic=True)
            rows = connection.execute(
                """
                WITH wanted AS (SELECT value FROM json_each(?)), records AS (
                    SELECT record_identity(site, url, raw_options_json) AS identity,
                           COALESCE(NULLIF(final_filepath, ''), final_file_path) AS path,
                           'file' AS path_kind
                    FROM tasks WHERE status = 'completed'
                    UNION ALL
                    SELECT record_identity(h.site, h.url, h.metadata_json),
                           CASE WHEN h.output_path = t.output_path
                                     AND COALESCE(t.final_filepath, '') = ''
                                     AND COALESCE(t.final_file_path, '') = ''
                                THEN '' ELSE h.output_path END,
                           CASE WHEN t.id IS NULL OR h.output_path = t.output_path
                                THEN 'unknown' ELSE 'file' END
                    FROM download_history h LEFT JOIN tasks t ON t.id = h.task_id
                    WHERE record_success(h.metadata_json)
                )
                SELECT identity, path, path_kind FROM records
                WHERE identity IN (SELECT value FROM wanted)
                """,
                (json.dumps(wanted),),
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            connection.close()

    def set_site_rule(
        self,
        domain: str,
        route_mode: str,
        cookie_mode: str = "default",
        *,
        options: Mapping[str, Any] | None = None,
    ) -> None:
        normalised_domain = domain.strip().lower().rstrip(".")
        if not normalised_domain:
            raise ValueError("domain is required")
        payload = json.dumps(options or {}, ensure_ascii=False, default=_json_default)
        with self.connection(write=True) as connection:
            connection.execute(
                """
                INSERT INTO site_rules(
                    domain, route_mode, cookie_mode, options_json, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(domain) DO UPDATE SET
                    route_mode=excluded.route_mode,
                    cookie_mode=excluded.cookie_mode,
                    options_json=excluded.options_json,
                    updated_at=excluded.updated_at
                """,
                (
                    normalised_domain,
                    route_mode,
                    cookie_mode,
                    payload,
                    _utc_now(),
                ),
            )

    def get_site_rule(self, domain: str) -> dict[str, Any] | None:
        normalised_domain = domain.strip().lower().rstrip(".")
        with self.connection() as connection:
            row = connection.execute(
                "SELECT * FROM site_rules WHERE domain = ?", (normalised_domain,)
            ).fetchone()
        if not row:
            return None
        result = dict(row)
        try:
            result["options"] = json.loads(result["options_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            result["options"] = {}
        return result

    def list_site_rules(self) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM site_rules ORDER BY domain"
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["options"] = json.loads(item["options_json"] or "{}")
            except (TypeError, json.JSONDecodeError):
                item["options"] = {}
            result.append(item)
        return result


__all__ = ["Database", "SCHEMA_VERSION", "TASK_COLUMNS"]
