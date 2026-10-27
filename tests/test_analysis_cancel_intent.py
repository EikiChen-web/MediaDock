"""Cancellation acceptance must govern metadata-analysis terminal classification.

Uses the existing fake QProcess through the real ProcessManager and consumers.
No executable, network request, ordinary GUI or Host is started.
"""
from __future__ import annotations

import json
import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QProcess

from mediadock.core.analyzer import MediaAnalyzer
import mediadock.core.process_manager as process_module
from mediadock.core.process_manager import ProcessManager, ProcessSpec
from mediadock.services.playlist_analysis_service import PlaylistAnalysisService
from mediadock.ui.backend import AppBackend
from test_download_coordinator import FakeSignal

# This committed target has no StopDiagnostics. Observe the real stop API and
# signals instead; do not emulate the missing diagnostic interface.
class FakeTimer:
    def __init__(self, parent=None):
        self.timeout = FakeSignal()
    def setSingleShot(self, value): pass
    def start(self, ms): pass
    def stop(self): pass


class FakeProcess:
    NotRunning = 0
    SeparateChannels = 0
    FailedToStart = 0
    def __init__(self, parent=None):
        for name in ("started", "readyReadStandardOutput", "readyReadStandardError",
                     "finished", "errorOccurred"):
            setattr(self, name, FakeSignal())
        self.running = False
        self.stdout = self.stderr = b""
        self.calls = []
    def state(self): return int(self.running)
    def processId(self): return 4321 if self.running else 0
    def setProcessChannelMode(self, value): pass
    def setProgram(self, value): pass
    def setArguments(self, value): pass
    def setWorkingDirectory(self, value): pass
    def setProcessEnvironment(self, value): pass
    def start(self): self.running = True; self.started.emit()
    def terminate(self): self.calls.append("terminate")
    def kill(self): self.calls.append("kill")
    def waitForFinished(self, ms): return not self.running
    def errorString(self): return "owned fake"
    def readAllStandardOutput(self):
        result, self.stdout = self.stdout, b""
        return result
    def readAllStandardError(self):
        result, self.stderr = self.stderr, b""
        return result


@pytest.fixture
def manager(monkeypatch):
    monkeypatch.setattr(process_module, "QProcess", FakeProcess)
    monkeypatch.setattr(process_module, "QTimer", FakeTimer)
    obj = ProcessManager()
    yield obj
    obj._process.running = False


def finish(manager, code, status=0):
    manager._process.running = False
    manager._process.finished.emit(code, status)



@pytest.fixture(scope="module", autouse=True)
def app():
    source_root = Path(__file__).resolve().parents[1] / "src"
    for target in (MediaAnalyzer, PlaylistAnalysisService, AppBackend, ProcessManager):
        assert Path(inspect.getfile(target)).resolve().is_relative_to(source_root)
    application = QCoreApplication.instance() or QCoreApplication([])
    yield application


@pytest.fixture(params=[MediaAnalyzer, PlaylistAnalysisService], ids=["media", "playlist"])
def analysis(request, manager):
    service = request.param(process_manager=manager)
    completed, failures, cancelled, stop_requests = [], [], [], []
    manager.stopRequested.connect(stop_requests.append)
    service.analysisCompleted.connect(completed.append)
    service.analysisFailed.connect(lambda *args: failures.append(args))
    service.analysisCancelled.connect(lambda: cancelled.append(True))
    service.analyze(
        "https://example.test/owned",
        command=ProcessSpec.create("not-executed", ["owned-analysis"]),
    )
    yield SimpleNamespace(
        service=service, manager=manager, completed=completed,
        failures=failures, cancelled=cancelled, stop_requests=stop_requests,
    )
    manager._process.running = False
    service.close()


def successful_output(analysis):
    if isinstance(analysis.service, PlaylistAnalysisService):
        payload = {
            "_type": "playlist", "id": "owned-list", "title": "Owned list",
            "entries": [{"id": "owned", "title": "Owned media"}],
        }
    else:
        payload = {"id": "owned", "title": "Owned media", "formats": []}
    analysis.manager._process.stdout = json.dumps(payload).encode() + b"\n"


def reject_after_initial_running_check(analysis, monkeypatch):
    # Model the existing request_stop rejection path without replacing it.
    # The consumer sees Running, then request_stop sees NotRunning.
    observed_states = iter((1, 0))
    readbacks = []
    before_signals = list(analysis.stop_requests)

    def state():
        value = next(observed_states, 0)
        readbacks.append(value)
        return value

    with monkeypatch.context() as change:
        change.setattr(analysis.manager._process, "state", state)
        assert analysis.service.cancel() is False
    assert readbacks == [1, 0]
    assert analysis.stop_requests == before_signals
    assert analysis.manager._process.calls == []


@pytest.mark.parametrize("exit_code", [0, 1], ids=["success", "failure"])
def test_rejected_cancel_preserves_real_terminal_result(analysis, monkeypatch, exit_code):
    reject_after_initial_running_check(analysis, monkeypatch)
    successful_output(analysis)
    analysis.manager._process.stderr = b"ERROR: HTTP Error 403: Forbidden\n"
    finish(analysis.manager, exit_code, QProcess.NormalExit)
    assert analysis.cancelled == [], "A rejected stop cannot authorize cancelled classification"
    assert bool(analysis.completed) is (exit_code == 0)
    assert bool(analysis.failures) is (exit_code != 0)


def test_rejected_cancel_does_not_hide_timeout(analysis, monkeypatch):
    analysis.manager.timedOut.emit()
    reject_after_initial_running_check(analysis, monkeypatch)
    finish(analysis.manager, 1, QProcess.CrashExit)
    assert analysis.cancelled == []
    assert analysis.failures[0][0] == "analysis_timeout"


@pytest.mark.parametrize("error_type", [RuntimeError, OSError])
def test_stop_exception_preserves_original_error_and_terminal_result(
    analysis, monkeypatch, error_type,
):
    original_error = error_type("owned stop failure")

    def fail_terminate():
        raise original_error

    monkeypatch.setattr(analysis.manager._process, "terminate", fail_terminate)
    with pytest.raises(error_type) as caught:
        analysis.service.cancel()
    assert caught.value is original_error
    successful_output(analysis)
    finish(analysis.manager, 0)
    assert analysis.cancelled == []
    assert len(analysis.completed) == 1


def test_accepted_cancel_retains_cancelled_classification(analysis):
    assert analysis.service.cancel() is True
    finish(analysis.manager, 1, QProcess.CrashExit)
    assert analysis.cancelled == [True]
    assert analysis.completed == analysis.failures == []


def test_synchronous_accepted_stop_observes_cancellation_intent(analysis, monkeypatch):
    successful_output(analysis)
    monkeypatch.setattr(analysis.manager._process, "terminate",
                        lambda: finish(analysis.manager, 0))
    assert analysis.service.cancel() is True
    assert analysis.cancelled == [True]
    assert analysis.completed == analysis.failures == []


def test_rejected_repeat_cancel_keeps_prior_accepted_intent(analysis, monkeypatch):
    assert analysis.service.cancel() is True
    analysis.manager._process.calls.clear()
    reject_after_initial_running_check(analysis, monkeypatch)
    finish(analysis.manager, 1, QProcess.CrashExit)
    assert analysis.cancelled == [True]
    assert analysis.failures == []


def test_inactive_cancel_does_not_request_stop(analysis, monkeypatch):
    analysis.manager._process.running = False
    original_stop = analysis.manager.request_stop
    requests = []

    def observed_stop(*args, **kwargs):
        requests.append((args, kwargs))
        return original_stop(*args, **kwargs)

    monkeypatch.setattr(analysis.manager, "request_stop", observed_stop)
    assert analysis.service.cancel() is False
    assert requests == []
    assert analysis.stop_requests == []
    assert analysis.manager._process.calls == []
    assert analysis.service._cancelled is False


def test_next_analysis_has_fresh_cancellation_intent(analysis):
    assert analysis.service.cancel() is True
    finish(analysis.manager, 1)
    analysis.cancelled.clear()
    analysis.service.analyze(
        "https://example.test/next",
        command=ProcessSpec.create("not-executed", ["next-analysis"]),
    )
    successful_output(analysis)
    finish(analysis.manager, 0)
    assert analysis.cancelled == []
    assert len(analysis.completed) == 1


def test_rejected_cancel_keeps_backend_error_notification(analysis, monkeypatch):
    toasts, logs = [], []
    toast = FakeSignal()
    toast.connect(lambda *args: toasts.append(args))
    playlist = isinstance(analysis.service, PlaylistAnalysisService)
    sink = SimpleNamespace(
        _active_analysis_request=object(), _analysis_busy=True,
        _active_request_is_current=lambda request: True,
        _clear_analysis_view=lambda: None, _connectivity_test="",
        _playlist_active_request=object(), _playlist_analysis_busy=True,
        _playlist_request_is_current=lambda request: True,
        _playlist_model=SimpleNamespace(clear=lambda: None),
        _playlist_result={"title": "old"}, _playlist_inspector_open=False,
        _log=SimpleNamespace(append=lambda *args, **kwargs: logs.append((args, kwargs))),
        toastRequested=toast, stateChanged=FakeSignal(),
    )
    failed_slot = AppBackend._playlist_analysis_failed if playlist else AppBackend._analysis_failed
    cancelled_slot = (
        AppBackend._playlist_analysis_cancelled if playlist else AppBackend._analysis_cancelled
    )
    analysis.service.analysisFailed.connect(lambda *args: failed_slot(sink, *args))
    analysis.service.analysisCancelled.connect(lambda: cancelled_slot(sink))
    reject_after_initial_running_check(analysis, monkeypatch)
    analysis.manager._process.stderr = b"ERROR: HTTP Error 403: Forbidden\n"
    finish(analysis.manager, 1)
    assert len(toasts) == 1 and toasts[0][1] == "error"
    assert len(logs) == 1
    assert (sink._playlist_analysis_busy if playlist else sink._analysis_busy) is False
    if playlist:
        assert sink._playlist_result == {}
