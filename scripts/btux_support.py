"""Bounded publication for this demo's own files on Windows."""
import json
import os
import time
from uuid import uuid4


def atomic_json(path, value):
    temporary = path.with_name(path.name+"."+uuid4().hex+".tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(json.dumps(value, indent=2).encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        # Our concurrent readers briefly hold Windows handles without DELETE
        # sharing. Retry this exact atomic rename only, for at most 0.5 seconds.
        deadline = time.monotonic()+.5
        while True:
            try:
                os.replace(temporary, path)
                return
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.01)
    finally:
        temporary.unlink(missing_ok=True)
