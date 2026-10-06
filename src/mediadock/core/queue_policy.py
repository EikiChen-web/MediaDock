"""Persistent scheduler policy, without native or Qt dependencies."""
from copy import deepcopy

RECOMMENDED = {"schema": 1, "mode": "independent", "bt": 4, "file": 2, "video": 1,
               "rotation": True, "rotation_seconds": 120, "independent_confirmed": True}


def validate_policy(value):
    if not isinstance(value, dict) or set(value) != set(RECOMMENDED):
        raise ValueError("并发设置字段无效")
    result = deepcopy(value)
    if (type(result["schema"]) is not int or result["schema"] != 1 or result["mode"] not in {"shared", "independent"}
            or any(type(result[key]) is not int or not 1 <= result[key] <= 8 for key in ("bt", "file", "video"))
            or sum(result[key] for key in ("bt", "file", "video")) > 16
            or type(result["rotation"]) is not bool or type(result["independent_confirmed"]) is not bool
            or type(result["rotation_seconds"]) is not int or not 120 <= result["rotation_seconds"] <= 3600):
        raise ValueError("每类并发需为 1–8，合计最多 16；无节点轮换至少 120 秒")
    return result


def legacy_policy():
    return {**RECOMMENDED, "mode": "shared", "independent_confirmed": False}


def category(task):
    options = task.get("raw_options") or {}
    return "bt" if "bt" in options else "file" if "file_transfer" in options else "video"
