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


@pytest.mark.parametrize("rc,count", [("RC2", 4), ("RC3", 5)])
def test_human_sanity_raw_magnets_and_all_fixture_addresses(tmp_path, rc, count):
    human_spec = importlib.util.spec_from_file_location("btux_human", Path(__file__).resolve().parents[1] / "scripts/btux_human.py")
    human = importlib.util.module_from_spec(human_spec); human_spec.loader.exec_module(human)
    records = [{"path": f"C:/owned/Season-{i}.torrent", "url": f"http://127.0.0.1:8181/Season-{i}.torrent",
                "magnet": f"magnet:?xt=urn:btih:{str(i)*40}&dn=Season-{i}&tr=http%3A%2F%2F127.0.0.1%3A8181%2Fannounce"} for i in range(count)]
    path = human.human_sanity(tmp_path, {"peerless": records[0], "seasons": records[1:], "base": "http://127.0.0.1:8181",
        "tracker": "http://127.0.0.1:8181/announce"}, candidate=f"MediaDock-BT-UX-Beta2-{rc}-fixture", binding_sha256="a"*64, demo_id="rc2human")
    text = path.read_text(encoding="utf-8")
    for record in records:
        assert record["path"] in text and record["url"] in text and record["magnet"] in text
    assert "\\u0026" not in text
    for suffix in ("/redirect", "/announce", "/trackers.txt", "/ordinary.bin", "/video"):
        assert "http://127.0.0.1:8181" + suffix in text
    assert "NOT_AVAILABLE" in text and "NOT_EXECUTED" in text
    assert f"{rc} HUMAN SANITY" in text
    checklist = text.split("Checklist:\n", 1)[1].split("\n\n", 1)[0].splitlines()
    assert len(checklist) == 8 and all(line.startswith(f"{i}. ") for i, line in enumerate(checklist, 1))
    if rc == "RC3":
        assert "Top navigation" in checklist[0] and "Seasons 1-4" in text
    root = Path(__file__).resolve().parents[1]
    command = (tmp_path / "REOPEN-GUI.cmd").read_text(encoding="utf-8")
    assert f'"{root / ".venv/Scripts/python.exe"}" -B "{root / "scripts/btux_demo.py"}" gui --id "rc2human"' in command
    assert str(tmp_path / "REOPEN-GUI.cmd") in text
