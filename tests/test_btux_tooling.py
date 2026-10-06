"""Windows atomic demo publication must survive readers and fail boundedly."""
import importlib.util
import json
from pathlib import Path
from threading import Thread
import time

import pytest

spec = importlib.util.spec_from_file_location("btux_support", Path(__file__).resolve().parents[1] / "scripts/btux_support.py")
support = importlib.util.module_from_spec(spec)
spec.loader.exec_module(support)


def test_publication_survives_short_reader_handle(tmp_path):
    path = tmp_path / "status.json"
    support.atomic_json(path, {"value": "old"})
    stream = path.open("rb")
    def release():
        time.sleep(.08)
        stream.close()
    worker = Thread(target=release)
    worker.start()
    try:
        support.atomic_json(path, {"value": "new"})
        assert json.loads(path.read_text()) == {"value": "new"}
        assert not list(tmp_path.glob("*.tmp"))
    finally:
        worker.join(timeout=1)
        stream.close()


def test_publication_exhaustion_retains_previous_value(tmp_path):
    path = tmp_path / "status.json"
    support.atomic_json(path, {"value": "old"})
    began = time.monotonic()
    with path.open("rb"):
        with pytest.raises(PermissionError): support.atomic_json(path, {"value": "new"})
    assert .4 < time.monotonic()-began < 1
    assert json.loads(path.read_text()) == {"value": "old"}
    assert not list(tmp_path.glob("*.tmp"))
