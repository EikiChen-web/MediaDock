from copy import deepcopy
from types import SimpleNamespace
import pytest

from mediadock.core.bt_network import default_profile, new_profile
from mediadock.core.bt_trackers import initial, edit, normalize_url, parse_list, native_rows, status_rows
from mediadock.bt_host import Host


def task():
    return {"private": False, "profile": default_profile(), "trackers": initial([
        {"url": "http://127.0.0.1:8181/a/secret?passkey=X%2fb&sig=AbC", "tier": 3},
        {"url": "http://127.0.0.1:8182/announce", "tier": 7}])}


def test_crud_preserves_identity_tiers_and_immutable_original():
    bt = task()
    original = deepcopy(bt["trackers"]["original"])
    identity = original[0]["id"]
    bt["trackers"] = edit(bt, "edit", identity=identity, url="http://127.0.0.1:8183/query?key=Ab%2F")
    assert bt["trackers"]["effective"][0]["id"] == identity
    assert bt["trackers"]["effective"][0]["tier"] == 3
    bt["trackers"] = edit(bt, "delete", identity=identity)
    bt["trackers"] = edit(bt, "add", text="http://127.0.0.1:8184/a\nhttp://127.0.0.1:8184/a")
    assert len(bt["trackers"]["effective"]) == 2
    assert bt["trackers"]["effective"][-1]["tier"] == 8
    assert bt["trackers"]["original"] == original
    bt["trackers"] = edit(bt, "restore")
    assert bt["trackers"]["effective"] == original
    assert bt["trackers"]["revision"] == 4


def test_normalization_preserves_signed_path_query_and_percent_encoding():
    assert normalize_url("HTTPS://TRACKER.Example:443/Ab/%2fb?passkey=XYZ&sig=AB%2FC") == "https://tracker.example/Ab/%2fb?passkey=XYZ&sig=AB%2FC"


@pytest.mark.parametrize("url", ["http://user:p@example.org/a", "file:///x", "http://x:0/a", "http://x:65536/a", "http://x/\x7f", "http://x/\n", "http://x/a#secret", "http://[::1]/a"])
def test_invalid_urls(url):
    with pytest.raises(ValueError):
        normalize_url(url)


@pytest.mark.parametrize("private", [True, None])
def test_private_or_unknown_cannot_supplement(private):
    bt = task()
    bt["private"] = private
    with pytest.raises(ValueError):
        edit(bt, "add", text="https://public.example/announce")


def test_socks_udp_retained_but_never_native_and_diagnostics_redacted():
    p = new_profile("socks5", consent=True, proxy_host="127.0.0.1", proxy_port=7897)
    config = initial(["udp://tracker.example:80/passkey-secret", "https://tracker.example/psecret?token=secret"])
    assert native_rows(config, p) == [{"url": "https://tracker.example/psecret?token=secret", "tier": 0}]
    result = status_rows(config, [], p)
    assert result[0]["state"] == "当前模式不可用"
    assert result[1]["state"] == "未知"
    assert "secret" not in str(result) and result[1]["next_allowed"] is None


def test_list_counts_and_explicit_limits():
    p = new_profile("direct", consent=True)
    parsed = parse_list("# source\nHTTPS://EXAMPLE.org:443/a?key=X\nhttps://example.org/a?key=X\nbroken\nudp://example.org:80/a", p)
    assert [parsed[k] for k in ("valid", "duplicate", "invalid", "unavailable")] == [2, 1, 1, 1]
    for text in ("\n".join(f"https://x.org/{i}" for i in range(501)), "<html>error</html>", "x" * (1024**2+1)):
        with pytest.raises(ValueError):
            parse_list(text, p)
    bt = task()
    with pytest.raises(ValueError, match="超限"):
        edit(bt, "add", text="\n".join(f"http://127.0.0.1/{i}" for i in range(201)))


def test_native_status_does_not_expose_error_message_and_reports_minimum():
    bt = task()
    row = bt["trackers"]["effective"][0]
    native = [{"url": row["url"], "verified": True, "endpoints": [{"info_hashes": [
        {"last_error": {"value": 0}, "min_announce": 123, "message": "passkey-private"}]}]}]
    result = status_rows(bt["trackers"], native, bt["profile"])
    assert result[0]["state"] == "已收到响应" and result[0]["next_allowed"] == 123
    assert "private" not in str(result)


def test_host_rejects_original_mutation_and_private_override():
    host = Host.__new__(Host)
    bt = task()
    metadata = {"trackers": [{"url": r["url"], "tier": r["tier"]} for r in bt["trackers"]["original"]], "private": False}
    assert host.checked_tracker_config(bt, metadata)["revision"] == 0
    bt["trackers"] = edit(bt, "delete", identity=bt["trackers"]["effective"][0]["id"])
    with pytest.raises(ValueError, match="Private"):
        host.checked_tracker_config(bt, {**metadata, "private": True})
    bt["trackers"]["original"] = []
    with pytest.raises(ValueError, match="原始"):
        host.checked_tracker_config(bt, metadata)


def test_native_datetime_status_is_json_serializable_and_unknown_is_not_fabricated():
    from datetime import datetime, timezone
    import json
    bt = task()
    instant = datetime(2026, 10, 7, tzinfo=timezone.utc)
    native = [{"url": bt["trackers"]["effective"][0]["url"], "endpoints": [{"info_hashes": [
        {"min_announce": instant, "next_announce": None, "last_error": {"value": 0}}]}]}]
    result = status_rows(bt["trackers"], native, bt["profile"])
    assert result[0]["next_allowed"] == instant.timestamp()
    assert result[1]["next_allowed"] is None
    json.dumps(result, allow_nan=False)
    native[0]["endpoints"][0]["info_hashes"][0]["min_announce"] = datetime(1958, 1, 1, tzinfo=timezone.utc)
    assert status_rows(bt["trackers"], native, bt["profile"])[0]["next_allowed"] is None


def test_effective_limit_counts_unique_trackers_after_append():
    values = [f"http://127.0.0.1/{i}" for i in range(150)]
    bt = {"private": False, "profile": default_profile(), "trackers": initial(values)}
    original = deepcopy(bt["trackers"])
    result = edit(bt, "add", text="\n".join(values), source="imported")
    assert len(result["effective"]) == 150
    assert result["effective"] == original["effective"]
    assert result["original"] == original["original"]


def test_unknown_udp_magnet_http_supplement_participates_before_socks_policy_rejection(tmp_path):
    p = new_profile("socks5", consent=True, proxy_host="127.0.0.1", proxy_port=7897)
    flags = SimpleNamespace(**{key: 1 << i for i, key in enumerate(("paused", "upload_mode", "default_dont_download",
        "apply_ip_filter", "override_trackers", "override_web_seeds", "duplicate_is_error", "disable_lsd", "disable_dht", "disable_pex"))})
    def params(_):
        return SimpleNamespace(trackers=["udp://tracker.example:80/announce"], tracker_tiers=[3], flags=0,
            ti=None, dht_nodes=[("198.51.100.7", 6881)],
            info_hashes=SimpleNamespace(v1="a"*40, has_v1=lambda: True, has_v2=lambda: False))
    host = Host.__new__(Host)
    host.lt = SimpleNamespace(parse_magnet_uri=params, torrent_flags=flags)
    host.generation = "host-generation"
    host.root = tmp_path; (tmp_path / "preview").mkdir()
    host.entries = {}
    host.ensure_session = lambda _: None
    additions = []
    host.session = SimpleNamespace(add_torrent=lambda value: additions.append(value) or SimpleNamespace())
    request = {"request": "command-id", "task": "abc", "attempt": 1, "generation": host.generation,
        "op": "preview", "data": {"profile": p, "network": "socks5", "magnet": "magnet:?xt=urn:btih:"+"a"*40+
        "&tr=udp://tracker.example:80/announce", "supplement": "https://tracker.example/announce", "public_consent": True,
        "disclosure_consent": False}}
    with pytest.raises(ValueError, match="确认"):
        host.dispatch(request)
    assert not additions
    request["data"]["disclosure_consent"] = True
    assert host.dispatch(request) == {"added": True}
    assert additions[0].trackers == ["https://tracker.example/announce"]
    assert additions[0].dht_nodes == []
    config = host.entries["abc"]["tracker_config"]
    assert config["original"][0]["url"].startswith("udp:")
    assert config["effective"][1]["source"] == "manual"
    # Exercise the subsequent real add dispatch with a cached metainfo/reserved
    # root. Old resume/original UDP rows must not suppress effective HTTP sources.
    import hashlib
    from mediadock.core.bt_transfer import make_bt_task
    (tmp_path / "metadata").mkdir()
    from test_bt_metainfo_rc5 import encode
    tiers = [[] for _ in range(max(row["tier"] for row in config["original"]) + 1)]
    for row in config["original"]:
        tiers[row["tier"]].append(row["url"].encode())
    blob = encode({b"announce-list": tiers})
    key = hashlib.sha256(blob).hexdigest()
    (tmp_path / "metadata" / (key+".torrent")).write_bytes(blob)
    meta = {"name": "owned", "hashes": {"v1": "a"*40}, "private": False, "profile": p,
            "metadata_key": key, "trackers": [{"url": r["url"], "tier": r["tier"]} for r in config["original"]],
            "tracker_config": config, "files": [{"index": 0, "path": "owned.bin", "size": 1, "pad": False, "symlink": False}]}
    info = SimpleNamespace(trackers=lambda: [SimpleNamespace(url=r["url"], tier=r["tier"]) for r in config["original"]], priv=lambda: False,
                           nodes=lambda: [], web_seeds=lambda: [])
    host.load_info = lambda _: info; host.describe = lambda _, source_trackers=None: {**meta, **({"trackers": source_trackers} if source_trackers is not None else {})}
    host.identity = lambda _: meta["hashes"]
    host.resume_path = lambda _: tmp_path / "missing.resume"
    host.lt.add_torrent_params = lambda: SimpleNamespace(flags=0)
    host.session.add_torrent = lambda value: additions.append(value) or SimpleNamespace(set_download_limit=lambda _: None,
        set_upload_limit=lambda _: None, resume=lambda: None)
    host.entries.clear()
    (tmp_path / "downloads").mkdir()
    persisted = make_bt_task(meta, str(tmp_path / "downloads"), [4], "socks5")
    host.dispatch({"request": "add-command", "task": persisted["id"], "attempt": 1, "generation": host.generation,
                   "op": "add", "data": {"profile": p, "network": "socks5", "bt": persisted["raw_options"]["bt"]}})
    assert additions[-1].trackers == ["https://tracker.example/announce"]


def test_private_metadata_alert_converges_without_another_status_request(tmp_path):
    import time
    class Other: pass
    class Metadata:
        def __init__(self, handle): self.handle = handle
    bt = task()
    bt["private"] = None; bt["public_tracker_consent"] = True
    config = edit(bt, "add", text="http://127.0.0.1/supplement")
    replacements = []
    info = SimpleNamespace(priv=lambda: True)
    handle = SimpleNamespace(status=lambda: SimpleNamespace(has_metadata=True), torrent_file=lambda: info,
                             replace_trackers=lambda value: replacements.append(value))
    queued = [Metadata(handle)]
    def alerts():
        result = queued[:]; queued.clear(); return result
    host = Host.__new__(Host)
    host.root = tmp_path; (tmp_path / "metadata").mkdir()
    host.profile = bt["profile"]; host.pending = {}
    host.session = SimpleNamespace(pop_alerts=alerts)
    names = ["peer_connect_alert", "peer_error_alert", "peer_disconnected_alert", "torrent_checked_alert", "file_prio_alert",
        "torrent_paused_alert", "torrent_resumed_alert", "save_resume_data_alert", "save_resume_data_failed_alert",
        "torrent_removed_alert", "file_error_alert", "torrent_error_alert", "tracker_error_alert", "tracker_announce_alert", "tracker_reply_alert"]
    host.lt = SimpleNamespace(**{name: Other for name in names}, metadata_received_alert=Metadata,
                              add_torrent_params=lambda: SimpleNamespace())
    host.load_info = lambda _: info
    host.describe = lambda _, source_trackers=None: {"private": True, "trackers": [{"url": row["url"], "tier": row["tier"]} for row in config["original"]],
                               "hashes": {"v1": "a"*40}, "files": []}
    from test_bt_metainfo_rc5 import encode
    blob = encode({b"info": {b"name": b"owned", b"private": 1, b"length": 1, b"piece length": 16384, b"pieces": b"x" * 20}})
    entry = {"handle": handle, "preview": True, "tracker_config": config, "original_blob": blob,
             "discovery_started": time.monotonic(), "discovery": {}, "peers": []}
    host.entries = {"preview": entry}
    host.poll()
    assert entry["metadata"]["private"] is True
    assert entry["tracker_config"]["effective"] == entry["tracker_config"]["original"]
    assert len(replacements) == 1 and len(replacements[0]) == 2
    assert not any(row["url"].endswith("supplement") for row in replacements[0])


def test_manual_announce_throttle_uses_native_default_min_interval(monkeypatch):
    import time
    clock = [0.0]
    monkeypatch.setattr("mediadock.bt_host.time.monotonic", lambda: clock[0])
    calls = []
    bt = task()
    handle = SimpleNamespace(status=lambda: SimpleNamespace(paused=False), force_reannounce=lambda *a: calls.append(a))
    host = Host.__new__(Host)
    host.generation = "generation"; host.pending = {}
    host.entries = {"abc": {"handle": handle, "attempt": 1, "preview": False,
                             "tracker_config": bt["trackers"], "announce_requested": None}}
    request = {"request": "id", "task": "abc", "attempt": 1, "generation": host.generation,
               "op": "announce", "data": {"revision": 0}}
    host.dispatch(request); host.dispatch(request)
    clock[0] = 29; host.dispatch(request)
    assert calls == [()]
    clock[0] = 30; host.dispatch(request)
    assert calls == [(), ()]
