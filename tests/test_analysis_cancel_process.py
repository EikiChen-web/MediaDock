"""Real owned QProcess integration on the committed personal-build baseline."""
from datetime import datetime, timezone
import hashlib
import inspect
import json
from pathlib import Path
import sys

import pytest

from mediadock.core.analyzer import MediaAnalyzer
from mediadock.core.process_manager import ProcessManager, ProcessSpec
from mediadock.services.playlist_analysis_service import PlaylistAnalysisService
from test_process_pipeline import HELPER, qapp, wait_for_signal


@pytest.fixture(params=[MediaAnalyzer, PlaylistAnalysisService], ids=["media", "playlist"])
def owned_analysis(request, qapp, tmp_path):
    source_root = Path(__file__).resolve().parents[1] / "src"
    for target in (request.param, ProcessManager):
        assert Path(inspect.getfile(target)).resolve().is_relative_to(source_root)
    manager = ProcessManager()
    service = request.param(process_manager=manager)
    finished, native_finished, cancelled, failures, stop_requests = [], [], [], [], []
    manager.finished.connect(lambda *args: finished.append(args))
    manager.stopRequested.connect(stop_requests.append)
    service.analysisCancelled.connect(lambda: cancelled.append(True))
    service.analysisFailed.connect(lambda *args: failures.append(args))

    def native_terminal(code, status):
        native_finished.append({
            "exit_code": int(code),
            "exit_status_value": int(status.value),
            "exit_status_name": status.name,
            "source": "OWNED_QPROCESS_FINISHED_SIGNAL",
        })

    manager._process.finished.connect(native_terminal)
    receipt = {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "consumer": request.param.__name__, "helper": str(HELPER),
        "helper_sha256": hashlib.sha256(HELPER.read_bytes()).hexdigest(),
        "program": sys.executable, "fixture_mode": "long",
        "ordinary_product_gui": "NOT_EXECUTED",
        "old_StopDiagnostics_API": "NOT_AVAILABLE_ON_COMMITTED_TARGET",
    }
    manager.started.connect(lambda: receipt.update(pid=manager.process_id))
    try:
        yield service, manager, receipt, finished, native_finished, cancelled, failures
    finally:
        receipt["before_close_running"] = manager.is_running
        try:
            service.close()
        finally:
            receipt.update(
                ended_utc=datetime.now(timezone.utc).isoformat(),
                process_manager_finished_signal=finished,
                actual_qprocess_finished=native_finished,
                cancelled=cancelled, failures=failures, stop_requests=stop_requests,
                direct_process_running=manager.is_running,
            )
            (tmp_path / "owned-process-receipt.json").write_text(
                json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8",
            )
        assert not manager.is_running, "Owned fake child did not stop"


def test_accepted_analysis_cancel_with_owned_child(owned_analysis):
    service, manager, receipt, finished, native_finished, cancelled, failures = owned_analysis
    ready = wait_for_signal(
        lambda: service.analyze(
            "https://example.test/not-requested",
            command=ProcessSpec.create(sys.executable, [str(HELPER), "long"]),
        ), manager.stdoutLine.connect,
    )
    assert ready and ready[0][0] == "long-running fixture ready"
    accepted = []
    terminal = wait_for_signal(
        lambda: accepted.append(service.cancel()), service.analysisCancelled.connect,
    )
    receipt["cancel_accepted"] = accepted
    assert accepted == [True]
    assert terminal and cancelled == [True]
    assert failures == []
    assert len(finished) == len(native_finished) == 1 and not manager.is_running
    assert receipt["pid"] > 0 and native_finished[0]["exit_status_value"] in (0, 1)


def test_analysis_timeout_with_owned_child(owned_analysis):
    service, manager, receipt, finished, native_finished, cancelled, failures = owned_analysis
    receipt["timeout_ms"] = 1200
    terminal = wait_for_signal(
        lambda: service.analyze(
            "https://example.test/not-requested",
            command=ProcessSpec.create(sys.executable, [str(HELPER), "long"], timeout_ms=1200),
        ), service.analysisFailed.connect, timeout_ms=7000,
    )
    assert terminal and terminal[0][0] == "analysis_timeout"
    assert len(failures) == 1 and cancelled == []
    assert len(finished) == len(native_finished) == 1 and not manager.is_running
    assert receipt["pid"] > 0 and native_finished[0]["exit_status_value"] in (0, 1)
