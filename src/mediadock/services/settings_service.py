"""JSON backed application settings with atomic writes."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from enum import Enum
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any, Callable

from ..models.settings import AppSettings, migrate_transfers


_FLAT_MODEL_PATHS: dict[str, tuple[str, str]] = {
    "download_directory": ("general", "download_directory"),
    "default_quality": ("general", "quality"),
    "default_container": ("general", "container"),
    "theme": ("general", "theme"),
    "completion_action": ("general", "completion_behavior"),
    "show_notifications": ("general", "show_notifications"),
    "keep_awake": ("general", "keep_awake"),
    "restore_unfinished_tasks": ("general", "restore_incomplete_tasks"),
    "socket_timeout": ("network", "connection_timeout"),
    "retries": ("network", "retries"),
    "fragment_retries": ("network", "fragment_retries"),
    "sleep_requests": ("network", "sleep_requests"),
    "sleep_interval_min": ("network", "sleep_interval_min"),
    "sleep_interval_max": ("network", "sleep_interval_max"),
    "cookie_file": ("cookies", "cookie_file"),
    "domain_cookie_modes": ("cookies", "site_modes"),
    "yt_dlp_path": ("advanced", "yt_dlp_path"),
    "ffmpeg_path": ("advanced", "ffmpeg_path"),
    "deno_path": ("advanced", "deno_path"),
    "archive_enabled": ("advanced", "archive_enabled"),
    "archive_directory": ("advanced", "archive_directory"),
    "concurrent_downloads": ("advanced", "concurrent_downloads"),
    "fragment_concurrency": ("advanced", "fragment_concurrency"),
    "custom_yt_dlp_args": ("advanced", "custom_yt_dlp_args"),
}


def _nested_get(data: Mapping[str, Any], path: tuple[str, str], default: Any) -> Any:
    group = data.get(path[0])
    if not isinstance(group, Mapping):
        return deepcopy(default)
    return deepcopy(group.get(path[1], default))


def _model_defaults_as_flat() -> dict[str, Any]:
    nested = AppSettings().to_dict()
    flat = {
        key: _nested_get(nested, path, None)
        for key, path in _FLAT_MODEL_PATHS.items()
    }
    cookies = nested["cookies"]
    flat["cookie_mode"] = cookies["youtube_mode"]
    site_cookie_modes = {
        "youtube": cookies["youtube_mode"],
        "generic": cookies["generic_mode"],
    }
    if cookies.get("bilibili_mode") is not None:
        site_cookie_modes["bilibili"] = cookies["bilibili_mode"]
    flat["site_cookie_modes"] = site_cookie_modes
    flat["schema_version"] = nested.get("schema_version", 1)
    flat["file_downloads"] = nested["file_downloads"]
    flat["queue"] = nested["queue"]
    flat["transfers"] = migrate_transfers(nested, flat["download_directory"])
    flat["network"] = {key: nested["network"][key] for key in ("proxy_url", "default_route")}
    # AppSettings currently has no dedicated fields for these UI/runtime hints.
    # Keeping them as extensions preserves forwards/backwards compatibility.
    flat["ffprobe_path"] = ""
    flat["log_level"] = "normal"
    return flat


DEFAULT_SETTINGS: dict[str, Any] = _model_defaults_as_flat()


def default_settings_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if base:
        return Path(base) / "MediaDock" / "settings.json"
    return Path.home() / ".mediadock" / "settings.json"


def _json_default(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    merged = deepcopy(dict(base))
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


def _nested_payload_to_flat(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Convert AppSettings JSON to the controller's stable flat key space."""

    groups = {"general", "network", "cookies", "advanced"}
    flat = {
        key: deepcopy(value)
        for key, value in payload.items()
        if key not in groups
    }
    for flat_key, path in _FLAT_MODEL_PATHS.items():
        group = payload.get(path[0])
        if isinstance(group, Mapping) and path[1] in group:
            flat[flat_key] = deepcopy(group[path[1]])

    cookies = payload.get("cookies")
    if isinstance(cookies, Mapping):
        site_modes = {
            "youtube": cookies.get("youtube_mode", "firefox"),
            "generic": cookies.get("generic_mode", "none"),
        }
        if cookies.get("bilibili_mode") is not None:
            site_modes["bilibili"] = cookies["bilibili_mode"]
        flat["site_cookie_modes"] = site_modes
        flat["cookie_mode"] = site_modes["youtube"]

    # Retain fields unknown to the current typed model.  Keeping them under
    # their original group lets a future model version recover them verbatim.
    known_by_group: dict[str, set[str]] = {group: set() for group in groups}
    for group, field in _FLAT_MODEL_PATHS.values():
        known_by_group[group].add(field)
    known_by_group["cookies"].update(
        {"youtube_mode", "bilibili_mode", "generic_mode"}
    )
    for group_name in groups:
        group = payload.get(group_name)
        if not isinstance(group, Mapping):
            continue
        unknown = {
            key: deepcopy(value)
            for key, value in group.items()
            if key not in known_by_group[group_name]
        }
        if unknown:
            flat[group_name] = unknown
    return flat


def _flat_payload_to_nested(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Build JSON accepted by ``AppSettings.from_dict`` from flat settings."""

    nested = AppSettings().to_dict()
    if isinstance(payload.get("network"), Mapping):
        nested["network"].update(deepcopy(payload["network"]))
    for flat_key, (group_name, field_name) in _FLAT_MODEL_PATHS.items():
        if flat_key in payload:
            nested[group_name][field_name] = deepcopy(payload[flat_key])
    site_modes = payload.get("site_cookie_modes")
    if not isinstance(site_modes, Mapping):
        site_modes = {}
    nested["cookies"]["youtube_mode"] = deepcopy(
        site_modes.get("youtube", payload.get("cookie_mode", "firefox"))
    )
    if "bilibili" in site_modes:
        nested["cookies"]["bilibili_mode"] = deepcopy(site_modes["bilibili"])
    nested["cookies"]["generic_mode"] = deepcopy(
        site_modes.get("generic", "none")
    )
    nested["schema_version"] = int(payload.get("schema_version", 1))
    nested["file_downloads"] = deepcopy(payload.get("file_downloads", nested["file_downloads"]))
    nested["queue"] = deepcopy(payload.get("queue", nested["queue"]))
    nested["transfers"] = deepcopy(payload.get("transfers", {}))
    return nested


def _normalise_payload(
    payload: Mapping[str, Any], defaults: Mapping[str, Any]
) -> dict[str, Any]:
    payload = deepcopy(dict(payload))
    network = dict(payload.get("network") or {})
    if network.get('proxy_url') and 'default_route' not in network:
        # Older files with an explicitly saved proxy had a Proxy default.
        # Preserve that interpretation; an absent settings file is Direct.
        network['default_route'] = 'proxy'
    if "proxy_url" not in network:
        legacy_proxy = payload.get("youtube_proxy", network.get("youtube_proxy"))
        if legacy_proxy is not None:
            network["proxy_url"] = legacy_proxy
            # An explicitly saved legacy proxy is an existing user's route;
            # the new-user Direct default must not silently replace it.
            network.setdefault("default_route", "proxy")
    # Legacy site rules are deliberately retired, never converted to overrides.
    for key in ("youtube_proxy", "youtube_proxy_required", "youtube_require_proxy",
                "bilibili_force_direct", "generic_route_mode", "generic_default_mode", "domain_routes"):
        payload.pop(key, None)
        network.pop(key, None)
    if network:
        payload["network"] = network
    has_model_groups = any(
        isinstance(payload.get(group), Mapping)
        for group in ("general", "network", "cookies", "advanced")
    )
    flat = _nested_payload_to_flat(payload) if has_model_groups else payload
    # If a transitional file contains both representations, explicit flat
    # values win over their nested equivalents.
    for key, value in payload.items():
        if key not in {"general", "network", "cookies", "advanced"}:
            flat[key] = deepcopy(value)
    # Migrate from the supplied representation before filling model defaults.
    # A missing type value inherits the user's shared directory, never a new
    # subdirectory or a previously merged factory value.
    flat["transfers"] = migrate_transfers(flat, str(flat.get("download_directory", defaults.get("download_directory", ""))))
    return _deep_merge(defaults, flat)


class SettingsService:
    """Owns the user's JSON settings file.

    Unknown keys are retained.  This is important when an older build opens a
    settings file written by a newer build.  Writes use ``os.replace`` in the
    destination directory, so the last valid file survives process interruption.
    """

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        defaults: Mapping[str, Any] | None = None,
        auto_load: bool = True,
    ) -> None:
        self.path = Path(path) if path is not None else default_settings_path()
        self.defaults = _normalise_payload(defaults or {}, DEFAULT_SETTINGS)
        self._settings = deepcopy(self.defaults)
        self._lock = threading.RLock()
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self.last_error: str | None = None
        if auto_load:
            self.load()

    @property
    def settings(self) -> dict[str, Any]:
        with self._lock:
            return deepcopy(self._settings)

    # Convenient aliases used by UI/controller layers.
    data = settings

    def load(self) -> dict[str, Any]:
        with self._lock:
            self.last_error = None
            if not self.path.exists():
                self._settings = deepcopy(self.defaults)
                return deepcopy(self._settings)
            try:
                with self.path.open("r", encoding="utf-8") as handle:
                    payload = json.load(handle)
                if not isinstance(payload, Mapping):
                    raise ValueError("settings root must be a JSON object")
                if "queue" not in payload:
                    from mediadock.core.queue_policy import legacy_policy
                    payload = {**payload, "queue": legacy_policy()}
                self._settings = _normalise_payload(payload, self.defaults)
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
                # Keep the invalid file intact for diagnosis/recovery.
                self.last_error = str(exc)
                self._settings = deepcopy(self.defaults)
            return deepcopy(self._settings)

    reload = load

    def save(self, settings: Mapping[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            if settings is not None:
                if not isinstance(settings, Mapping):
                    raise TypeError("settings must be a mapping")
                self._settings = _normalise_payload(settings, self.defaults)
            payload = json.dumps(
                self._settings,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                default=_json_default,
            )
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path: Path | None = None
            try:
                descriptor, temporary_name = tempfile.mkstemp(
                    prefix=f".{self.path.name}.",
                    suffix=".tmp",
                    dir=self.path.parent,
                )
                temporary_path = Path(temporary_name)
                with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(payload)
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary_path, self.path)
                temporary_path = None
                self.last_error = None
            finally:
                if temporary_path is not None:
                    try:
                        temporary_path.unlink(missing_ok=True)
                    except OSError:
                        pass
            snapshot = deepcopy(self._settings)
        self._notify(snapshot)
        return snapshot

    def load_model(self, *, reload: bool = False) -> AppSettings:
        """Return the strongly typed settings model used by core services."""

        flat = self.load() if reload else self.settings
        return AppSettings.from_dict(_flat_payload_to_nested(flat))

    def save_model(
        self,
        model: AppSettings,
        *,
        preserve_unknown: bool = True,
        extensions: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Persist an AppSettings instance while retaining future JSON keys."""

        if not isinstance(model, AppSettings):
            raise TypeError("model must be an AppSettings instance")
        model_flat = _nested_payload_to_flat(model.to_dict())
        with self._lock:
            previous = deepcopy(self._settings)
            base = self._settings if preserve_unknown else self.defaults
            payload = _deep_merge(base, model_flat)
            if extensions:
                payload = _deep_merge(payload, extensions)
            try:
                return self.save(payload)
            except OSError:
                self._settings = previous
                raise

    def get(self, key: str, default: Any = None) -> Any:
        """Read a top-level or dotted key, e.g. ``site_cookie_modes.youtube``."""

        with self._lock:
            current: Any = self._settings
            for part in key.split("."):
                if not isinstance(current, Mapping) or part not in current:
                    return deepcopy(default)
                current = current[part]
            return deepcopy(current)

    def set(self, key: str, value: Any, *, save: bool = False) -> dict[str, Any]:
        if not key or any(not part for part in key.split(".")):
            raise ValueError("key must not be empty")
        with self._lock:
            parts = key.split(".")
            current: dict[str, Any] = self._settings
            for part in parts[:-1]:
                nested = current.get(part)
                if not isinstance(nested, dict):
                    nested = {}
                    current[part] = nested
                current = nested
            current[parts[-1]] = deepcopy(value)
            snapshot = deepcopy(self._settings)
        if save:
            return self.save()
        self._notify(snapshot)
        return snapshot

    def update(
        self,
        changes: Mapping[str, Any],
        *,
        save: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(changes, Mapping):
            raise TypeError("changes must be a mapping")
        with self._lock:
            self._settings = _deep_merge(self._settings, changes)
            snapshot = deepcopy(self._settings)
        if save:
            return self.save()
        self._notify(snapshot)
        return snapshot

    def reset(self, *, save: bool = False) -> dict[str, Any]:
        with self._lock:
            self._settings = deepcopy(self.defaults)
            snapshot = deepcopy(self._settings)
        if save:
            return self.save()
        self._notify(snapshot)
        return snapshot

    def subscribe(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def unsubscribe(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def _notify(self, snapshot: dict[str, Any]) -> None:
        with self._lock:
            listeners = tuple(self._listeners)
        for callback in listeners:
            try:
                callback(deepcopy(snapshot))
            except Exception:
                # A UI listener must never make a settings write fail.
                continue


__all__ = ["DEFAULT_SETTINGS", "SettingsService", "default_settings_path"]
