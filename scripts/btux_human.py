"""Plain-text test data for the isolated fixture, never imported by product UI."""
from pathlib import Path


def human_sanity(work, ready, *, candidate="source", binding_sha256="", demo_id=""):
    rc3 = "-RC3-" in str(candidate)
    lines = ["MediaDock v0.3.0-beta2 " + ("RC3" if rc3 else "RC2") + " HUMAN SANITY", "",
             "Candidate: " + str(candidate), "Binding SHA256: " + binding_sha256, "",
             "All URLs below are raw strings. Loopback fixtures only; production data is isolated.", ""]
    for index, record in enumerate([ready["peerless"], *ready["seasons"]]):
        lines.extend([f"Season-{index} path:", record["path"], f"Season-{index} URL:", record["url"],
                      f"Season-{index} Magnet:", record["magnet"], ""])
    for label, value in (
        ("Redirect torrent URL", ready["base"] + "/redirect"),
        ("Actual fixture Tracker URL", ready["tracker"]),
        ("Tracker list source URL", ready["base"] + "/trackers.txt"),
        ("HTTP fixture URL", ready["base"] + "/ordinary.bin"),
        ("Video fixture URL", ready["base"] + "/video"),
        ("Private fixture", ready.get("private", {}).get("path", "NOT_AVAILABLE - use a separate owned private torrent"))):
        lines.extend([label + ":", value, ""])
    checklist = [
        "1. Top navigation: Video / HTTP / BT workspaces and live n/cap counters.",
        "2. Each workspace displays only its own engine tasks.",
        "3. Settings: Downloads / BT-Magnet / Video scroll to the last item; fixed footer never covers content.",
        "4. BT 3 / HTTP 2 / Video 1 advance real payload at the same time.",
        "5. Switching workspaces leaves downloads running and retains input drafts.",
        "6. BT concurrency 3 -> Save -> 4 -> Save; fourth healthy task can start.",
        "7. Tracker: add -> click row -> visible selection -> edit -> delete -> restore original.",
        "8. Pause -> normal GUI close -> reopen same demo ID: tasks and task configuration persist.",
    ] if rc3 else [
        "1. Settings: General / Downloads and queue / Network / BT and Magnet / Video / Components and diagnostics.",
        "2. Import: no global editors; global BT link navigates to Settings.",
        "3. Task card: task settings opens the correct task.",
        "4. Tracker: add -> click row -> visible selection -> edit -> delete -> restore original.",
        "5. Private readonly; unknown Magnet needs both confirmations for supplemental Trackers.",
        "6. Settings -> Downloads: BT concurrency 3 -> Save -> 4 -> Save.",
        "7. BT / HTTP / video all advance payload concurrently.",
        "8. Pause -> resume -> close GUI -> reopen with same demo ID: task configuration persists.",
    ]
    lines.extend(["Checklist:", *checklist,
        "", "Season-0 has no seed, for waiting_peers rotation. " + ("Seasons 1-4" if rc3 else "Seasons 1-3") + " have owned seeds.",
        "Tracker lists never apply to private/unknown tasks without the existing consent contract.",
        "Human verdict: NOT_EXECUTED until a human completes this checklist.", ""])
    if demo_id:
        import re
        if not re.fullmatch("[a-z0-9]{4,20}", demo_id):
            raise ValueError("Alphanumeric demo ID required")
        root = Path(__file__).resolve().parents[1]
        interpreter, script = root / ".venv/Scripts/python.exe", root / "scripts/btux_demo.py"
        for filename, operation in (("REOPEN-GUI.cmd", "gui"), ("STOP-DEMO.cmd", "stop")):
            companion = Path(work) / filename
            with companion.open("x", encoding="utf-8", newline="") as stream:
                stream.write(f'@echo off\r\n"{interpreter}" -B "{script}" {operation} --id "{demo_id}"\r\nexit /b %errorlevel%\r\n')
            lines.extend([filename + ":", str(companion), ""])
        lines.extend(["Keep the foreground demo running. Close the GUI normally, then run REOPEN-GUI.cmd to reuse the same DB and fixture.",
                      "Use STOP-DEMO.cmd or Ctrl+C in the foreground demo to stop its owned processes.", ""])
    path = Path(work) / "HUMAN-SANITY.txt"
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write("\n".join(lines))
    return path
