from copy import deepcopy
import json

import pytest

from mediadock.core.bt_network import default_profile, new_profile, session_settings, task_profile, validate_profile, validate_sources
from mediadock.core.bt_transfer import make_bt_task
from test_bt_core import metadata
from test_aria2_ui import backend, qapp


@pytest.mark.parametrize("mode", ["direct", "socks5"])
def test_public_mode_requires_consent(mode):
    with pytest.raises(ValueError, match="明确确认"):
        new_profile(mode)


@pytest.mark.parametrize("field,value", [("mode", []), ("id", 123), ("schema", True), ("proxy_host", 2130706433)])
def test_malformed_saved_profile_fails_with_safe_validation_error(field, value):
    p = new_profile("socks5", consent=True, proxy_host="127.0.0.1", proxy_port=1080)
    p[field] = value
    with pytest.raises(ValueError):
        validate_profile(p)


@pytest.mark.parametrize("host", ["localhost", "user:secret@127.0.0.1", "::1", "0.0.0.0", "169.254.1.1", "224.0.0.1"])
def test_proxy_rejects_unsupported_address_or_authentication(host):
    with pytest.raises(ValueError):
        new_profile("socks5", consent=True, proxy_host=host, proxy_port=1080)


def test_socks_policy_is_complete_at_construction_and_independent():
    profile = new_profile("socks5", consent=True, proxy_host="127.0.0.1", proxy_port=1080)
    settings = session_settings(profile)
    assert settings["proxy_type"] == 2
    assert settings["proxy_peer_connections"] and settings["proxy_tracker_connections"] and settings["proxy_hostnames"]
    assert settings["validate_https_trackers"]
    assert not settings["listen_interfaces"]
    for key in ("enable_dht", "enable_lsd", "enable_upnp", "enable_natpmp", "enable_incoming_utp", "enable_outgoing_utp", "enable_incoming_tcp"):
        assert not settings[key]
    assert "force_proxy" not in settings
    assert not settings["dht_bootstrap_nodes"]
    assert not session_settings(default_profile())["enable_dht"]


def test_udp_only_is_explicitly_rejected_but_valid_alternate_discovery_is_retained():
    p = new_profile("socks5", consent=True, proxy_host="127.0.0.1", proxy_port=1080)
    udp = "udp://tracker.example:80/announce"
    with pytest.raises(ValueError, match="仅 UDP"):
        validate_sources(p, trackers=[udp])
    peers, trackers = validate_sources(p, "magnet:?x.pe=127.0.0.2:1234&tr=" + udp)
    assert peers == [["127.0.0.2", 1234]] and not trackers
    _, trackers = validate_sources(p, trackers=[udp, "https://tracker.example/announce"])
    assert trackers == ["https://tracker.example/announce"]


@pytest.mark.parametrize("field", ["utp", "ipv6", "dht", "pex", "udp_tracker"])
def test_unverified_socks_capabilities_cannot_be_injected(field):
    p = new_profile("socks5", consent=True, proxy_host="127.0.0.1", proxy_port=1080)
    p[field] = True
    with pytest.raises(ValueError):
        validate_profile(p)


def test_task_records_the_confirmed_profile_without_mutable_aliases(tmp_path):
    meta = metadata()
    meta["profile"] = new_profile("direct", consent=True, dht=True, pex=True)
    task = make_bt_task(meta, str(tmp_path), [4, 0], "direct")
    bt = task["raw_options"]["bt"]
    assert task_profile(bt) == meta["profile"]
    assert json.loads(json.dumps(bt))["profile"] == meta["profile"]
    meta["profile"]["generation"] = "f" * 32
    assert bt["profile"]["generation"] != meta["profile"]["generation"]
    assert task_profile({"network": "loopback"}) == default_profile()
    with pytest.raises(ValueError, match="未确认"):
        task_profile({"network": "direct"})


def test_profile_mismatch_waits_for_confirmation_without_taking_a_slot(backend, tmp_path):
    meta = metadata()
    meta["profile"] = new_profile("direct", consent=True)
    task = backend._queue.enqueue(make_bt_task(meta, str(tmp_path), [4, 0], "direct"), start=True)
    assert task["id"] not in backend._queue.running_ids
    actual = backend._queue.get_task(task["id"])
    assert actual["status"] == "pending"
    assert actual["wait_reason"] == "需要确认网络配置"
    assert backend.btController.owner.process is None


def test_task_reassignment_is_explicit_and_keeps_attempt_history(backend, tmp_path):
    controller = backend.btController
    task = backend._queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], "loopback"))
    bt = deepcopy(task["raw_options"]["bt"])
    bt["network_history"] = [{"attempt": 1, "profile": default_profile()}]
    bt["peers"] = [["127.0.0.1", 1234]]
    backend._queue.update_bt(task["id"], bt)
    controller._profile = new_profile("direct", consent=True)
    assert task_profile(backend._queue.get_task(task["id"])["raw_options"]["bt"])["mode"] == "loopback"
    assert controller.adoptCurrentProfile(task["id"])
    actual = backend._queue.get_task(task["id"])["raw_options"]["bt"]
    assert actual["profile"] == controller.networkProfile
    assert actual["network_history"] == bt["network_history"]
    assert actual["peers"] == []
    assert controller.owner.process is None


def test_preview_does_not_silently_enable_public_network(backend):
    controller = backend.btController
    controller.readSource("magnet:?xt=urn:btih:" + "a" * 40, "direct")
    assert not controller.busy and controller.owner.process is None
    assert "明确应用" in controller.message


def test_switch_waits_for_qt_convergence_and_confirmed_old_host_exit(backend, qapp):
    from threading import Event
    from types import SimpleNamespace
    from test_aria2_http import until
    controller = backend.btController
    entered, release = Event(), Event()
    saved = []
    old_profile = controller.networkProfile
    class Owner:
        process = None
        def close(self):
            entered.set()
            assert release.wait(3)
    old = Owner()
    controller.owner = old
    controller._owners = [old]
    controller._save_profile = lambda value: saved.append(value)
    pauses = []
    controller.queue = SimpleNamespace(tasks=[
        {"id": "bt", "status": "downloading", "raw_options": {"bt": {}}},
        {"id": "http", "status": "downloading", "raw_options": {"file": {}}}],
        pause=lambda task_id, schedule: pauses.append((task_id, schedule)))
    controller.preview_active = True
    try:
        assert controller.applyNetwork("direct", "", 0, 0, True, True, True, True)
        controller._await_switch()
        assert pauses == [("bt", False)]
        assert controller.preview_cancel.is_set() and not entered.is_set()
        assert controller.networkProfile == old_profile and controller.switching
        controller._apply(controller.preview_generation, "preview", {"value": None, "error": "", "cancelled": True})
        until(qapp, entered.is_set)
        assert controller.networkProfile == old_profile and not saved
        assert controller.switching
        release.set()
        until(qapp, lambda: not controller.switching)
        assert saved == [controller.networkProfile]
        assert controller.networkProfile["generation"] != old_profile["generation"]
        assert controller.owner is not old and controller.owner.process is None
    finally:
        release.set()
        controller.queue = backend._queue


@pytest.mark.parametrize("status", ["failed", "skipped", "completed", "cancelled"])
def test_terminal_bt_rows_do_not_block_network_switch(backend, qapp, tmp_path, status):
    from test_aria2_http import until
    task = make_bt_task(metadata(), str(tmp_path), [4, 0], "loopback")
    task["status"] = status
    task = backend._queue.enqueue(task)
    controller = backend.btController
    old = controller.networkProfile
    assert controller.applyNetwork("direct", "", 0, 0, False, False, False, True)
    until(qapp, lambda: not controller.switching)
    assert controller.networkProfile["mode"] == "direct"
    assert backend._queue.get_task(task["id"])["status"] == status
    assert task_profile(backend._queue.get_task(task["id"])["raw_options"]["bt"]) == old


def test_switch_setup_error_leaves_old_profile_retryable(backend, tmp_path, monkeypatch):
    controller = backend.btController
    backend._queue.enqueue(make_bt_task(metadata(), str(tmp_path), [4, 0], "loopback"))
    old = controller.networkProfile
    def fail(*args, **kwargs):
        raise OSError("personal-sensitive-path")
    monkeypatch.setattr(backend._queue.queue_for("bt"), "pause", fail)
    assert not controller.applyNetwork("direct", "", 0, 0, False, False, False, True)
    assert not controller.switching and not controller._switch_timer.isActive()
    assert controller._next_profile is None and controller.networkProfile == old
    assert "sensitive" not in controller.message and controller.owner.process is None
