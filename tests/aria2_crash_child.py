"""Owned subprocess used solely by the forced-exit integration test."""
import json
from pathlib import Path
import sys
import time

from test_aria2_http import Harness, NAMESPACE, QApplication, until


def main():
    app = QApplication([])
    root, output, url, marker = sys.argv[1:]
    h = Harness(Path(root))
    try:
        task_id = h.add(url, Path(output), connections=1)
        until(app, lambda: h.state(task_id)["downloaded_bytes"] > 2*1024*1024)
        transfer = h.state(task_id)["raw_options"][NAMESPACE]
        control = Path(transfer["part"] + ".aria2")
        until(app, lambda: control.exists())
        temporary = Path(marker + ".writing")
        temporary.write_text(json.dumps({"id": task_id, "gid": transfer["gid"], "aria2_pid": h.engine.owner.process.pid}))
        temporary.rename(marker)
        while True:
            app.processEvents()
            time.sleep(.02)
    finally:
        h.close()


if __name__ == "__main__":
    main()
