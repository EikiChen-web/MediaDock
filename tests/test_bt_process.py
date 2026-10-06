import pytest
from io import BytesIO
from types import SimpleNamespace
from mediadock.services.bt_process import BtProcess
from mediadock.core.bt_network import PROTOCOL, HOST_VERSION


@pytest.mark.parametrize("reason", ["running", "pipe_protocol_error", "normal_close", "bounded_shutdown"])
def test_dead_host_eof_and_cleanup_record_exit_without_losing_specific_reason(tmp_path, reason):
    owner = BtProcess([], tmp_path)
    owner.exit_reason = reason
    owner.process = SimpleNamespace(pid=123, poll=lambda: 7, wait=lambda **kw: 7, returncode=7,
                                    stdin=BytesIO(), stdout=BytesIO(), stderr=BytesIO())
    owner._read()
    expected = "host_exited" if reason == "running" else reason
    assert owner.exit_reason == expected
    assert owner.diagnostics()["exit_code"] == 7
    owner.close()
    assert owner.diagnostics()["exit_reason"] == expected


def test_diagnostics_observe_exit_before_reader_finishes(tmp_path):
    owner = BtProcess([], tmp_path)
    owner.exit_reason = "running"
    owner.process = SimpleNamespace(pid=123, poll=lambda: 9)
    assert owner.diagnostics()["exit_reason"] == "host_exited"
    assert owner.diagnostics()["exit_code"] == 9


@pytest.mark.parametrize("field", ["protocol", "version", "host_version", "pid"])
def test_incompatible_handshake_stops_before_any_network_command(tmp_path, field):
    import json
    owner = BtProcess([], tmp_path)
    owner.process = SimpleNamespace(pid=123)
    owner.start = lambda: None
    commands = []
    closed = []
    owner.close = lambda: closed.append(True)
    hello = {"protocol": PROTOCOL, "version": "2.1.1.0", "host_version": HOST_VERSION, "pid": 123}
    hello[field] = "incompatible"
    def put(encoded, timeout):
        payload = json.loads(encoded)
        commands.append(payload["op"])
        future, _, _ = owner.pending[payload["request"]]
        future.set_result({"ok": True, "value": hello})
    owner.outgoing = SimpleNamespace(put=put)
    with pytest.raises(RuntimeError, match="不兼容"):
        owner.request("preview", "abc", 1, {"network": "direct"})
    assert commands == ["hello"] and closed == [True]
    assert owner.handshake is None and owner.pending == {}


@pytest.mark.parametrize("packaged,advertised,expected,accepted", [
    (False, "0.3.0-beta2", None, True),
    (True, "0.3.0-beta2", "0.3.0-beta2", True),
    (True, "0.3.0-beta3", HOST_VERSION, False),
])
def test_handshake_uses_protocol_and_pinned_component_identity(tmp_path, packaged, advertised, expected, accepted):
    import json
    owner = BtProcess([], tmp_path, component_directory=tmp_path if packaged else None)
    owner.process = SimpleNamespace(pid=123)
    owner.start = lambda: None
    owner._component_host_version = expected
    closed = []
    owner.close = lambda: closed.append(True)
    hello = {"protocol": PROTOCOL, "version": "2.1.1.0", "host_version": advertised, "pid": 123}
    def put(encoded, timeout):
        payload = json.loads(encoded)
        future, _, _ = owner.pending[payload["request"]]
        future.set_result({"ok": True, "value": hello})
    owner.outgoing = SimpleNamespace(put=put)
    if accepted:
        assert owner.request("hello") == hello
        assert not closed
    else:
        with pytest.raises(RuntimeError, match="不兼容"):
            owner.request("hello")
        assert closed


def test_uncertain_add_queries_same_identity_without_second_add(tmp_path):
    owner = BtProcess([], tmp_path)
    calls = []
    def request(op, *args, **kwargs):
        calls.append(op)
        if op == "add":
            raise TimeoutError()
        return {"present": True, "attempt": 3}
    owner.request = request
    assert owner.add_converged("add", "abc", 3, {}) == {"added": True}
    assert calls == ["add", "inspect"]
    assert not owner.closed


@pytest.mark.parametrize("pid", [None, True, -1, 0, "123", 124])
def test_packaged_handshake_never_accepts_other_pid(tmp_path, pid):
    owner = BtProcess([], tmp_path, component_directory=tmp_path)
    owner.process = SimpleNamespace(pid=123)
    assert not owner._matches_host_pid(pid)


def test_development_pid_requires_owned_job(tmp_path):
    owner = BtProcess([], tmp_path, source_root=tmp_path)
    owner.process = SimpleNamespace(pid=123)
    assert not owner._matches_host_pid(124)


def test_uncertain_add_unreachable_host_is_closed_before_slot_release(tmp_path):
    owner = BtProcess([], tmp_path)
    def request(*args, **kwargs):
        raise RuntimeError("pipe failure")
    owner.request = request
    with pytest.raises(RuntimeError, match="添加结果无法确认"):
        owner.add_converged("preview", "abc", 1, {})
    assert owner.closed


def test_lost_stop_reply_preserves_healthy_shared_host(tmp_path):
    owner = BtProcess([], tmp_path)
    receipt = {"stopped": True, "resume_saved": True}
    def request(op, *args, **kwargs):
        if op == "stop":
            raise TimeoutError()
        return {"present": False, "stop": receipt}
    owner.request = request
    assert owner.stop_converged("abc", 1) == receipt
    assert not owner.closed
