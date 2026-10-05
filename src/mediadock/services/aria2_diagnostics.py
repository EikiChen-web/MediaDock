"""Bounded structured aria2 evidence; raw process output never reaches disk."""
from collections import deque
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from threading import Lock

from mediadock.core.progress_parser import sanitize_log_line


class Aria2Diagnostics:
    def __init__(self, root: Path, session: str):
        self.path = root / "events.jsonl"
        self.session = session
        self.lock = Lock()
        self.tail = deque(maxlen=32)

    def record(self, event, **fields):
        # Callers supply codes/numbers only, never exception messages or RPC args.
        row = {"utc": datetime.now(timezone.utc).isoformat(), "session": self.session,
               "event": event, **fields}
        with self.lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if self.path.exists() and self.path.stat().st_size >= 1_048_576:
                    self.path.replace(self.path.with_suffix(".previous.jsonl"))
                with self.path.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row, ensure_ascii=True) + "\n")
            except OSError:
                # Diagnostics must not change transfer/lifecycle decisions.
                pass

    def drain(self, stream, channel):
        try:
            for raw in iter(lambda: stream.readline(4096), b""):
                text = sanitize_log_line(raw)
                safe = {"channel": channel, "bytes": len(raw)}
                code = re.search(r"\berrorCode=(\d{1,4})\b", text)
                if code:
                    safe["aria2_error_code"] = int(code[1])
                safe["error"] = bool(re.search(r"\b(?:ERROR|Exception)\b", text))
                # Even sanitized free text can contain arbitrary URL paths/tokens.
                with self.lock:
                    self.tail.append(safe)
        except (OSError, ValueError):
            pass
        finally:
            stream.close()

    def output_tail(self):
        with self.lock:
            return list(self.tail)
