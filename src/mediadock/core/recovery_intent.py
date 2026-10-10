"""Normal-exit admission intent; a paused status alone is never consent."""
from collections.abc import Mapping
import json
import re

from .queue_identity import task_identity

EXIT_INTENT = "normal_exit_interruption"
STARTUP_HOLD = "startup_admission_hold"
USER_START_HOLD = "user_start_required"
RECOVERABLE = frozenset({"analyzing", "downloading", "merging", "checking"})


def interruption(task, *, confirmed=None):
    options = task.get("raw_options") or {}
    if not isinstance(options, Mapping):
        return None
    value = options.get(EXIT_INTENT)
    if not isinstance(value, Mapping):
        return None
    engine, kind = task_identity(task)
    if (type(value.get("schema")) is not int or value["schema"] != 1
            or value.get("reason") != "normal_exit"
            or value.get("task_id") != task.get("id")
            or value.get("engine") != engine or value.get("queue_kind") != kind
            or not isinstance(value.get("prior_status"), str)
            or value["prior_status"] not in RECOVERABLE
            or not isinstance(value.get("token"), str)
            or not re.fullmatch(r"[0-9a-f]{32}", value["token"])
            or type(value.get("confirmed")) is not bool):
        return None
    if confirmed is not None and value["confirmed"] is not confirmed:
        return None
    return value


def sync_options(task):
    task["raw_options_json"] = json.dumps(task["raw_options"], ensure_ascii=False)


def clear_interruption(task, *, clear_hold=True, clear_user_hold=False):
    options = task["raw_options"]
    options.pop(EXIT_INTENT, None)
    if clear_hold:
        options.pop(STARTUP_HOLD, None)
    if clear_user_hold:
        options.pop(USER_START_HOLD, None)
    sync_options(task)


def mark_interruption(task, token):
    engine, kind = task_identity(task)
    task["raw_options"][EXIT_INTENT] = {
        "schema": 1, "reason": "normal_exit", "task_id": task["id"],
        "engine": engine, "queue_kind": kind, "prior_status": task["status"],
        "token": token, "confirmed": False, "stop_confirmed": False,
    }
    sync_options(task)


def recoverable_exit(task, *, token=None, confirmed=True):
    value = interruption(task, confirmed=confirmed)
    options = task.get("raw_options") or {}
    bt = options.get("bt", {}) if isinstance(options, Mapping) else {}
    if not isinstance(bt, Mapping):
        return False
    return bool(value and (token is None or value["token"] == token)
                and value.get("stop_confirmed") is True and task.get("status") == "paused"
                and not options.get(USER_START_HOLD)
                and not bt.get("file_operation")
                and not task.get("error_code") and not bt.get("selected_complete"))
