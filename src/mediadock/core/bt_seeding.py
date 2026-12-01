"""BT auto-seeding policy validation and presentation helpers. No Qt or native imports."""
from __future__ import annotations

from copy import deepcopy

from .bt_errors import BtInputError

MAX_SEEDING_MINUTES = 7 * 24 * 60  # 10080 minutes (7 days)

DEFAULT_SEEDING_POLICY = {"schema": 1, "mode": "timed", "duration_minutes": 60}
OFF_SEEDING_POLICY = {"schema": 1, "mode": "off", "duration_minutes": 0}


def validate_seeding_policy(value):
    """Validate and normalize a persisted BT post-completion seeding policy."""
    if not isinstance(value, dict) or set(value) != {"schema", "mode", "duration_minutes"}:
        raise BtInputError("BT 做种策略字段不受支持")
    if type(value["schema"]) is not int or value["schema"] != 1:
        raise BtInputError("BT 做种策略版本不受支持")
    mode = value["mode"]
    if not isinstance(mode, str) or mode not in {"off", "timed", "continuous"}:
        raise BtInputError("BT 做种模式无效")
    minutes = value["duration_minutes"]
    if type(minutes) is not int:
        raise BtInputError("BT 做种时长必须是整数分钟")
    if mode == "timed":
        if not 1 <= minutes <= MAX_SEEDING_MINUTES:
            raise BtInputError(f"定时做种时长需为 1 至 {MAX_SEEDING_MINUTES} 分钟")
    elif minutes != 0:
        raise BtInputError("非定时做种模式时长必须为 0")
    return {"schema": 1, "mode": mode, "duration_minutes": minutes}


def new_seeding_policy(mode="timed", duration_minutes=60):
    """Construct and validate a BT post-completion seeding policy."""
    if mode in {"off", "continuous"}:
        duration_minutes = 0
    return validate_seeding_policy(
        {"schema": 1, "mode": mode, "duration_minutes": duration_minutes}
    )


def task_seeding_policy(bt):
    """Read a task's effective seeding policy without retroactively enabling legacy tasks."""
    if not isinstance(bt, dict) or "seeding_policy" not in bt:
        return deepcopy(OFF_SEEDING_POLICY)
    return validate_seeding_policy(bt["seeding_policy"])


def format_seeding_policy(policy):
    """Render a concise human-readable label for a validated seeding policy."""
    checked = validate_seeding_policy(policy)
    mode = checked["mode"]
    if mode == "off":
        return "完成后停止（不自动做种）"
    if mode == "continuous":
        return "完成后持续做种"
    minutes = checked["duration_minutes"]
    if minutes % 60 == 0:
        return f"完成后做种 {minutes // 60} 小时"
    if minutes > 60:
        hours, rem = divmod(minutes, 60)
        return f"完成后做种 {hours} 小时 {rem} 分钟"
    return f"完成后做种 {minutes} 分钟"


def format_seeding_duration(seconds):
    """Format elapsed or remaining seeding seconds for UI status lines."""
    try:
        total = max(0, int(seconds))
    except (TypeError, ValueError):
        return "0:00"
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def verified_selected_bytes(bt):
    """Return verified selected non-pad content size in bytes, or 0 if unavailable."""
    if not isinstance(bt, dict):
        return 0
    files = bt.get("files") or []
    prios = bt.get("priorities") or []
    total = 0
    for entry, prio in zip(files, prios):
        if not prio or entry.get("pad"):
            continue
        size = entry.get("size")
        if type(size) is int and size > 0:
            total += size
    if bt.get("selected_complete") and total > 0:
        return total
    progress = bt.get("file_progress") or []
    if bt.get("file_verified") and progress:
        verified = 0
        for entry, prio, done in zip(files, prios, progress):
            if not prio or entry.get("pad"):
                continue
            if type(done) is int and done > 0:
                verified += done
        if verified > 0:
            return verified
    return 0


def format_share_ratio(uploaded_bytes, verified_bytes):
    """Format share ratio (uploaded payload / verified selected content) or '不可用'."""
    if (
        isinstance(uploaded_bytes, bool)
        or isinstance(verified_bytes, bool)
        or not isinstance(uploaded_bytes, (int, float))
        or not isinstance(verified_bytes, (int, float))
    ):
        return "不可用"
    if uploaded_bytes < 0 or verified_bytes <= 0:
        return "不可用"
    return f"{float(uploaded_bytes) / float(verified_bytes):.2f}"
