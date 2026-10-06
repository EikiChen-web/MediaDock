"""Versioned tracker configuration, independent of native and Qt objects."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import math
import re
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from .bt_errors import BtInputError
from .bt_network import validate_profile

MAX_TRACKERS = 200
MAX_SOURCE_ENTRIES = 500


def normalize_url(value):
    if (not isinstance(value, str) or not value or len(value) > 8192
            or any(ord(c) <= 32 or ord(c) == 127 for c in value)):
        raise BtInputError("Tracker 地址无效")
    try:
        parsed = urlsplit(value)
        host, port = parsed.hostname, parsed.port
        if (parsed.scheme.lower() not in {"http", "https", "udp"} or not host
                or parsed.username is not None or parsed.password is not None
                or parsed.fragment or ":" in host or (port is not None and not 0 < port < 65536)):
            raise ValueError()
        host = host.encode("idna").decode("ascii").lower()
        if not re.fullmatch(r"[a-z0-9.-]+", host) or host.startswith(".") or ".." in host:
            raise ValueError()
        scheme = parsed.scheme.lower()
        authority = host + (":" + str(port) if port is not None and port != {"http": 80, "https": 443}.get(scheme) else "")
        # Preserve the path, query and percent encoding exactly. Even a slash can
        # participate in a tracker signature, so do not insert a default path.
        return urlunsplit((scheme, authority, parsed.path, parsed.query, ""))
    except (ValueError, UnicodeError):
        raise BtInputError("Tracker 地址无效或协议/认证不受支持") from None


def safe_label(value):
    parsed = urlsplit(normalize_url(value))
    return parsed.scheme + "://" + parsed.netloc + "/[路径及查询已隐藏]"


def available(value, profile):
    p = validate_profile(profile)
    parsed = urlsplit(normalize_url(value))
    if p["mode"] == "loopback" and parsed.hostname != "127.0.0.1":
        return False
    return parsed.scheme != "udp" or p["udp_tracker"]


def rows(values, source="original", *, limit=MAX_TRACKERS):
    if not isinstance(values, list) or len(values) > MAX_SOURCE_ENTRIES + MAX_TRACKERS:
        raise BtInputError("Tracker 列表超限")
    result, seen, identities = [], set(), set()
    for item in values:
        item = {"url": item} if isinstance(item, str) else deepcopy(item)
        if not isinstance(item, dict):
            raise BtInputError("Tracker 数据无效")
        url = normalize_url(item.get("url"))
        tier = item.get("tier", 0)
        identity = item.get("id") or uuid4().hex
        origin = item.get("source", source)
        if (type(tier) is not int or not 0 <= tier <= 255 or origin not in {"original", "manual", "imported"}
                or not isinstance(identity, str) or not re.fullmatch("[0-9a-f]{32}", identity) or identity in identities):
            raise BtInputError("Tracker 分组或身份无效")
        if url in seen:
            continue
        seen.add(url)
        identities.add(identity)
        result.append({"id": identity, "url": url, "tier": tier, "source": origin})
        if len(result) > limit:
            raise BtInputError("Tracker 生效列表超限")
    return result


def initial(values):
    original = rows(values)
    return {"schema": 1, "original": original, "effective": deepcopy(original),
            "revision": 0, "applied_revision": None}


def configuration(bt, original=None):
    value = bt.get("trackers")
    if value is None:
        return initial(original or [])
    if (not isinstance(value, dict) or value.get("schema") != 1
            or type(value.get("revision")) is not int or value["revision"] < 0):
        raise BtInputError("Tracker 配置版本无效")
    result = deepcopy(value)
    result["original"] = rows(value["original"])
    result["effective"] = rows(value["effective"])
    return result


def edit(bt, action, *, identity="", url="", text="", source="manual"):
    if bt.get("private"):
        raise BtInputError("Private torrent 的授权 Tracker 只读")
    if bt.get("private") is None and not bt.get("public_tracker_consent"):
        raise BtInputError("未知 Magnet 需要明确公开声明及 Tracker 披露确认")
    config = configuration(bt)
    effective = config["effective"]
    if action == "restore":
        effective = deepcopy(config["original"])
    elif action in {"edit", "delete"}:
        entry = next((item for item in effective if item["id"] == identity), None)
        if entry is None:
            raise BtInputError("Tracker 已变更，请重新选择")
        if action == "delete":
            effective.remove(entry)
        else:
            entry.update(url=normalize_url(url), source="manual")
    elif action == "add":
        additions = parse_list(text or url, profile=bt["profile"])
        if additions["invalid"] or not additions["valid"]:
            raise BtInputError("Tracker 输入含无效条目或为空")
        tier = min(255, max((item["tier"] for item in effective), default=-1) + 1)
        effective.extend({"url": value, "tier": tier, "source": source} for value in additions["urls"])
    else:
        raise BtInputError("Tracker 操作无效")
    config["effective"] = rows(effective)
    config["revision"] += 1
    config["applied_revision"] = None
    return config


def parse_list(text, profile):
    if not isinstance(text, str) or len(text.encode("utf-8")) > 1024 * 1024:
        raise BtInputError("Tracker 列表超过 1 MiB")
    if re.search(r"(?i)<\s*(?:!doctype|html|body|script)\b", text):
        raise BtInputError("不是有效 Tracker 文本列表")
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith(("#", ";"))]
    if len(lines) > MAX_SOURCE_ENTRIES:
        raise BtInputError("单来源 Tracker 超过 500 条")
    result = {"urls": [], "valid": 0, "duplicate": 0, "invalid": 0, "unavailable": 0}
    seen = set()
    for line in lines:
        try:
            url = normalize_url(line)
        except BtInputError:
            result["invalid"] += 1
            continue
        if url in seen:
            result["duplicate"] += 1
            continue
        seen.add(url)
        result["urls"].append(url)
        result["valid"] += 1
        result["unavailable"] += not available(url, profile)
    return result


def native_rows(config, profile):
    return [{"url": row["url"], "tier": row["tier"]} for row in config["effective"] if available(row["url"], profile)]


def status_rows(config, native, profile):
    by_url = {normalize_url(item["url"]): item for item in native}
    result = []
    for row in config["effective"]:
        item = by_url.get(row["url"], {})
        infos = [info for endpoint in item.get("endpoints", []) for info in endpoint.get("info_hashes", [])]
        if not infos and "last_error" in item:
            infos = [item]
        errors = [info.get("last_error", {}).get("value", 0) for info in infos]
        def timestamp(value):
            if isinstance(value, datetime):
                value = (value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value).timestamp()
            return value if type(value) in {int, float} and math.isfinite(value) and value > 0 else None
        next_times = [timestamp(info.get("min_announce")) for info in infos]
        next_times = [value for value in next_times if value is not None]
        state = ("当前模式不可用" if not available(row["url"], profile) else "通告中" if any(info.get("updating") for info in infos)
                 else "重试中" if any(errors) else "已收到响应" if item.get("verified") else "未知")
        result.append({"id": row["id"], "label": safe_label(row["url"]), "tier": row["tier"],
                       "source": row["source"], "state": state, "error_code": next((n for n in errors if n), None),
                       "next_allowed": max(next_times) if next_times else None})
    return result
