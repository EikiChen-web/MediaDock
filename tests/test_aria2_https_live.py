"""Opt-in bounded positive TLS qualification against a pinned official text file."""
import hashlib
import os
from pathlib import Path
import urllib.request

import pytest
from test_aria2_http import Harness, qapp, until, NAMESPACE


@pytest.mark.skipif(os.environ.get("MEDIADOCK_TEST_PUBLIC_HTTPS") != "1", reason="explicit public HTTPS gate only")
def test_official_pinned_https(tmp_path, qapp):
    url = "https://raw.githubusercontent.com/aria2/aria2/release-1.37.0/COPYING"
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=10) as response:
            reference = response.read(65537)
    except OSError:
        pytest.skip("UNVERIFIED: public HTTPS unavailable")
    assert 0 < len(reference) <= 65536
    expected = hashlib.sha256(reference).hexdigest()
    h = Harness(tmp_path / "state")
    try:
        task_id = h.add(url, tmp_path / "output", name="official-copying.txt", expected=expected)
        until(qapp, lambda: h.state(task_id)["status"] in {"completed", "failed"}, timeout=35)
        task = h.state(task_id)
        assert task["status"] == "completed", task["error_message"]
        assert Path(task["final_filepath"]).read_bytes() == reference
        assert task["raw_options"][NAMESPACE]["sha256"] == expected
        print(f"PUBLIC_HTTPS_BYTES={len(reference)} SHA256={expected}")
    finally:
        h.close()
