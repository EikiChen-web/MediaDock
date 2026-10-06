import pytest
from io import BytesIO
from types import SimpleNamespace
from mediadock.services.bt_process import BtProcess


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
