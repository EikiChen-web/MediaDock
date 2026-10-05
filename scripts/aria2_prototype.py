"""Launch the source prototype with project-only tools and isolated local data."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--demo", action="store_true", help="serve generated 12 MiB fixtures on loopback")
    parser.add_argument("--smoke-test", action="store_true")
    args = parser.parse_args()
    python = ROOT / ".venv" / "Scripts" / "python.exe"
    tool = ROOT / "tools" / "aria2" / "aria2c.exe"
    if not python.is_file() or not tool.is_file():
        raise SystemExit("Project .venv or tools/aria2/aria2c.exe is missing")
    workspace = (args.workspace or ROOT / ".cache" / ("aria2-gui-" + uuid4().hex[:8])).resolve()
    if not workspace.is_relative_to((ROOT / ".cache").resolve()) or workspace == (ROOT / ".cache").resolve():
        raise SystemExit("Workspace must be a dedicated directory below this project's .cache")
    data, output, temp = (workspace / name for name in ("data", "downloads", "temp"))
    for folder in (data, output, temp):
        folder.mkdir(parents=True, exist_ok=True)
    settings = data / "settings.json"
    if not settings.exists():
        with settings.open("x", encoding="utf-8") as stream:
            json.dump({"download_directory": str(output), "show_notifications": False,
                       "concurrent_downloads": 2, "archive_directory": str(data / "archives"),
                       "tool_updates": {"check_on_startup": False}}, stream, ensure_ascii=False)
    env = dict(os.environ)
    env.update(MEDIADOCK_PROJECT_ROOT=str(ROOT), MEDIADOCK_DATA_DIR=str(data),
               PYTHONPATH=str(ROOT / "src"), TEMP=str(temp), TMP=str(temp))
    fixture = None
    if args.demo:
        # Development harness only; this module is never imported by the product.
        sys.path.insert(0, str(ROOT / "tests"))
        from http_file_fixture import CONTENT_SHA256, FileFixture
        fixture = FileFixture(delay=.035)
        fixture.__enter__()
        print("Demo URL: " + fixture.url + "/range.bin", flush=True)
        print("Demo SHA256: " + CONTENT_SHA256, flush=True)
    print("Workspace: " + str(workspace), flush=True)
    print("Files: " + str(output), flush=True)
    command = [str(python), "-B", "-m", "mediadock.main"]
    if args.smoke_test:
        command.append("--smoke-test")
        env.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_CONTROLS_STYLE="Basic")
    try:
        return subprocess.call(command, cwd=ROOT, env=env)
    finally:
        if fixture is not None:
            fixture.__exit__(None, None, None)


if __name__ == "__main__":
    raise SystemExit(main())
