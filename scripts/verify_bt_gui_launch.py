"""Run the handoff GUI command, verify its owned window, then close it normally."""
import argparse
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from mediadock.services.owned_process_job import OwnedProcessJob
from bt_demo import process_handle


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    args = parser.parse_args()
    work = ROOT / ".cache/bt2a/demo"
    command = [str(ROOT / ".venv/Scripts/python.exe"), "-B", str(ROOT / "scripts/bt_demo.py"),
               "gui", "--host", str(Path(args.host).resolve())]
    with (work / "gui-launch.stderr.log").open("wb") as errors:
        process = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=errors,
                                   text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            job = OwnedProcessJob(process)
        except Exception:
            process.kill()
            process.wait(timeout=10)
            raise
        messages = queue.Queue(maxsize=10)
        def reader():
            for line in process.stdout:
                try:
                    messages.put_nowait(json.loads(line))
                except (ValueError, queue.Full):
                    pass
        worker = threading.Thread(target=reader, daemon=True)
        worker.start()
        handle = None
        try:
            event = messages.get(timeout=15)
            assert event["event"] == "gui_started"
            kernel, handle, creation = process_handle(event["pid"], event["creation"])
            user = ctypes.WinDLL("user32", use_last_error=True)
            callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            user.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
            user.EnumWindows.restype = wintypes.BOOL
            user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            user.GetWindowThreadProcessId.restype = wintypes.DWORD
            user.IsWindowVisible.argtypes = [wintypes.HWND]
            user.IsWindowVisible.restype = wintypes.BOOL
            user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user.PostMessageW.restype = wintypes.BOOL
            windows = []
            @callback_type
            def find(hwnd, unused):
                pid = wintypes.DWORD()
                user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value == event["pid"] and user.IsWindowVisible(hwnd):
                    windows.append(hwnd)
                return True
            deadline = time.monotonic() + 20
            while not windows and time.monotonic() < deadline:
                user.EnumWindows(find, 0)
                time.sleep(.1)
            assert windows, "Owned visible GUI window not found"
            time.sleep(2)
            for hwnd in windows:
                assert kernel.WaitForSingleObject(handle, 0) == 258
                current = wintypes.DWORD()
                user.GetWindowThreadProcessId(hwnd, ctypes.byref(current))
                assert current.value == event["pid"]
                assert user.PostMessageW(hwnd, 0x10, 0, 0)  # WM_CLOSE to this child only.
            assert process.wait(timeout=20) == 0
            assert kernel.WaitForSingleObject(handle, 5000) == 0
            receipt = {"status": "PASS", "command": command, "gui_pid": event["pid"],
                       "creation": creation, "visible_window": True, "normal_exit": True}
        finally:
            if handle is not None:
                kernel.CloseHandle(handle)
            job.close()
            process.wait(timeout=10)
            worker.join(timeout=3)
            process.stdout.close()
            assert not worker.is_alive()
        (work / "gui-launch-result.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        print(json.dumps(receipt), flush=True)


if __name__ == "__main__":
    main()
