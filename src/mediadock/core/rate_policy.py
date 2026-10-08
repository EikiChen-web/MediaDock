"""Adopt session/daemon rates without discarding historical task requests."""
from copy import deepcopy


def adopt_global_rates(options, kind):
    value = deepcopy(options)
    policy = dict(value.get("rate_policy", {}))
    history = dict(policy.get("historical_requested", {}))
    for direction in (("download", "upload") if kind == "bt" else ("download",)):
        key = direction + "_limit"
        requested = value.get(key, 0)
        if requested:
            history.setdefault(key, requested)
        value[key] = 0
    value["rate_policy"] = {"schema": 1, "scope": "bt_session" if kind == "bt" else "aria2_daemon",
                            "historical_requested": history}
    return value
