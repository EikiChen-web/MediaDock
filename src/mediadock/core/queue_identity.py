"""Stable storage identity for the three download schedulers."""
from collections.abc import Mapping
import json

ENGINE_KINDS = {"yt_dlp": "video", "aria2_http": "http", "libtorrent_bt": "bt"}
ALIASES = {"yt-dlp": "yt_dlp", "media": "yt_dlp", "legacy_media": "yt_dlp"}


def task_identity(task):
    options = task.get("raw_options", task.get("raw_options_json", {}))
    if isinstance(options, str):
        try:
            options = json.loads(options)
        except (ValueError, TypeError):
            options = {}
    options = options if isinstance(options, Mapping) else {}
    bt, http = options.get("bt"), options.get("file_transfer")
    if bt is not None and http is not None:
        raise ValueError("任务包含冲突的下载引擎")
    namespace = bt if bt is not None else http
    engine = (namespace.get("engine") if isinstance(namespace, Mapping) else None)
    engine = engine or options.get("engine") or task.get("engine") or "yt_dlp"
    engine = ALIASES.get(str(engine), str(engine))
    # Unknown engines remain visible as quarantined video records; routing
    # still rejects their engine, rather than silently treating them as media.
    kind = ENGINE_KINDS.get(engine, "video")
    if task.get("queue_kind") and task["queue_kind"] != kind:
        raise ValueError("任务队列身份与下载引擎不一致")
    return engine, kind
