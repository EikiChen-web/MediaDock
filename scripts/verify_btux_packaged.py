"""Read-only validation of the isolated, actual packaged GUI demonstration."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import sqlite3
import time

from btux_demo import ROOT, digest, package, state


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def category(row):
    raw = json.loads(row["raw_options_json"])
    return "bt" if "bt" in raw else "file" if "file_transfer" in raw else "video"


def growth_windows(samples, identities, healthy_hashes):
    overlap, files, bt = [], [], []
    for before, after in zip(samples, samples[1:]):
        if not 0 < after["at"]-before["at"] <= 2:
            continue
        a, b = before.get("seed_traffic"), after.get("seed_traffic")
        if not a or not b or not 0 < b["at"]-a["at"] <= 2:
            continue
        if not 0 <= before["at"]-a["at"] <= 2 or not 0 <= after["at"]-b["at"] <= 2:
            continue
        old = {r["id"]: r for r in before.get("tasks") or []}
        new = {r["id"]: r for r in after.get("tasks") or []}
        if not all(i in old and i in new for ids in identities.values() for i in ids):
            continue
        advancing = {kind: [i for i in identities[kind] if new[i]["bytes"] > old[i]["bytes"]]
                     for kind in ("file", "video")}
        native = [h for h in healthy_hashes if b["by_hash"][h]["payload_upload"] > a["by_hash"][h]["payload_upload"]]
        # The fixture is isolated and publishes actual native seed payload bytes.
        # Receiving task bytes must advance too; a seed's state name is insufficient.
        receiving = [i for i in identities["bt"] if new[i]["bytes"] > old[i]["bytes"]
                     and new[i]["attempt"] == old[i]["attempt"]
                     and (new[i].get("hashes") or {}).get("v1") in native]
        if len(advancing["file"]) == 2: files.append(after["at"])
        if len(native) >= 2 and len(receiving) >= 2: bt.append(after["at"])
        if native and receiving and advancing["file"] and advancing["video"]:
            overlap.append({"start": before["at"], "end": after["at"],
                "native_seed_payload_growth": sum(b["by_hash"][h]["payload_upload"]-a["by_hash"][h]["payload_upload"] for h in native),
                "file_growth": sum(new[i]["bytes"]-old[i]["bytes"] for i in advancing["file"]),
                "video_growth": sum(new[i]["bytes"]-old[i]["bytes"] for i in advancing["video"])})
    return overlap, files, bt


def rotation_receipt(samples, identity):
    """Conservative lower bound from uninterrupted, fresh owner-state samples."""
    start, last, token, proven = None, None, None, False
    checkpoint = 0
    for sample in samples:
        row = next((r for r in sample.get("tasks") or [] if r["id"] == identity), None)
        now = sample["at"]
        current = (row.get("attempt"), row.get("profile_generation")) if row else None
        fresh_zero = (row and row["bytes"] == 0 and row["peers"] == 0 and row["uploaded"] == 0
            and type(row.get("updated_age")) in {int,float} and math.isfinite(row["updated_age"])
            and -.1 <= row["updated_age"] <= 2 and None not in current)
        if row and row["status"] == "pending" and (row["resume_generation"] or 0) > 0:
            assert proven, "Yield without a measured continuous 120-second lower bound"
            assert last is not None and 0 <= now-last <= 2
            assert fresh_zero and current == token and row["resume_generation"] > checkpoint
            return {"continuous_start": start, "last_waiting": last, "pending_at": now,
                    "lower_bound_seconds": last-start, "attempt_profile": token}
        valid = fresh_zero and row["status"] == "downloading" and row["phase"] == "waiting_peers"
        if valid:
            if last is None or current != token or not 0 < now-last <= 2:
                start = now
            token, last = current, now
            checkpoint = row["resume_generation"] or 0
            proven = now-start >= 120
        elif row and proven and current == token and row["status"] in {"paused", "stopping"}:
            # The already-proven interval may end during asynchronous checkpoint.
            # Stop delivery is bounded by the subsequent pending receipt.
            if not 0 <= now-last <= 2: start, last, token, proven = None, None, None, False
        else:
            start, last, token, proven = None, None, None, False
    raise AssertionError("No confirmed rotation receipt")


def tracker_receipt(samples, identity, final_config):
    expected_ids = {r["id"] for r in final_config["effective"]}
    revision = final_config["revision"]
    applied = checkpoint = None
    for sample in samples:
        row = next((r for r in sample.get("tasks") or [] if r["id"] == identity), None)
        if not row: continue
        matching = (row["tracker_revision"] == revision and row["tracker_applied"] == revision
                    and set(row["tracker_ids"]) == expected_ids)
        if applied is None and matching and row["status"] == "downloading":
            applied = (sample["at"], row["attempt"], row["resume_generation"] or 0)
        elif applied is not None and checkpoint is None and matching and row["status"] == "paused":
            if sample["at"] > applied[0] and row["attempt"] == applied[1] and row["resume_generation"] > applied[2]:
                checkpoint = sample["at"]
        elif checkpoint is not None and matching and row["attempt"] > applied[1] and row["status"] == "downloading":
            return {"deleted_config_ack_at": applied[0], "pause_checkpoint_at": checkpoint,
                    "resumed_ack_at": sample["at"], "revision": revision, "effective_ids": sorted(expected_ids)}
    raise AssertionError("No ordered delete-ACK/checkpoint/resume-ACK receipt")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["mark", "verify"])
    parser.add_argument("--id", required=True)
    parser.add_argument("--binding", required=True)
    parser.add_argument("--binding-sha256", required=True)
    parser.add_argument("--mark", choices=["magnet_metadata_before_selection", "restart_paused_checked", "rotation_ui"])
    args = parser.parse_args()
    if not re.fullmatch("[a-z0-9]{4,20}", args.id): raise ValueError("Fresh demo ID required")
    work = ROOT / ".cache/btux" / ("demo"+args.id)
    candidate = package(args.binding, args.binding_sha256)
    current = state(work)
    assert current["source"] is False
    assert all(Path(v["command"][0]).resolve() == candidate / "MediaDock.exe" for v in current["launches"])
    if args.mode == "mark":
        assert args.mark and current["state"] == "running" and current["gui_running"]
        snapshot = current["latest"]
        assert 0 <= time.monotonic()-snapshot["at"] < 2
        if args.mark == "magnet_metadata_before_selection":
            info_hash = current["demo"]["seasons"][2]["info_hash"]
            assert "x.pe=" not in current["demo"]["seasons"][2]["magnet"]
            assert not any((r.get("hashes") or {}).get("v1") == info_hash for r in snapshot["tasks"])
            assert snapshot["seed_traffic"]["by_hash"][info_hash]["payload_upload"] == 0
        elif args.mark == "restart_paused_checked":
            assert len(current["launches"]) >= 2 and len(snapshot["tasks"]) == 7
            assert all(r["status"] in {"paused", "completed"} for r in snapshot["tasks"])
        elif args.mark == "rotation_ui":
            info_hash = current["demo"]["peerless"]["info_hash"]
            row = next(r for r in snapshot["tasks"] if (r.get("hashes") or {}).get("v1") == info_hash)
            assert row["status"] == "pending" and row["resume_generation"] > 0 and row["bytes"] == 0
        with (work / (args.mark+".json")).open("x", encoding="utf-8") as stream:
            json.dump({"kind": args.mark, "at": time.monotonic(), "snapshot": snapshot,
                       "authority": "UI observation; counters independently sampled"}, stream, indent=2)
        print("UI observation recorded: "+args.mark)
        return
    assert current["state"] == "stopped" and current["fixture_exit"] == 0
    assert not current["cleanup_errors"] and not current["forced_gui_cleanup"]
    assert len(current["launches"]) >= 2
    for launch in current["launches"]:
        assert launch["exit"] == 0 and not launch["cleanup"]["terminated"]
        assert launch["cleanup"]["active_before_cleanup"] == launch["cleanup"]["active_after_cleanup"] == 0
    with sqlite3.connect((work / "data/mediadock.db").as_uri()+"?mode=ro", uri=True) as connection:
        connection.row_factory = sqlite3.Row
        rows = [dict(r) for r in connection.execute("SELECT * FROM tasks")]
    identities = {kind: {r["id"] for r in rows if category(r) == kind} for kind in ("bt", "file", "video")}
    assert {k: len(v) for k,v in identities.items()} == {"bt": 4, "file": 2, "video": 1}
    demo = current["demo"]
    peerless_hash = demo["peerless"]["info_hash"]
    bt_rows = {json.loads(r["raw_options_json"])["bt"]["hashes"]["v1"]: r for r in rows if category(r) == "bt"}
    assert len(bt_rows) == 4
    paused = bt_rows[peerless_hash]
    assert paused["status"] == "paused" and paused["downloaded_bytes"] == 0
    for record in demo["seasons"]:
        row = bt_rows[record["info_hash"]]
        raw = json.loads(row["raw_options_json"])["bt"]
        assert row["status"] == "completed" and raw["selected_complete"]
        root = Path(raw["root"]).resolve()
        assert root.is_relative_to((work / "data/downloads").resolve())
        for name, expected in record["sha256"].items(): assert digest(root / name) == expected
        assert digest(record["path"]) == record["metainfo_sha256"]
    chosen = json.loads(bt_rows[demo["seasons"][0]["info_hash"]]["raw_options_json"])["bt"]
    assert chosen["import_source"] == demo["base"]+"/redirect"
    config = chosen["trackers"]
    assert config["revision"] >= 2 and config["applied_revision"] == config["revision"]
    assert len(config["effective"]) == 1 and config["effective"][0]["source"] == "manual"
    assert not {r["id"] for r in config["original"]} & {r["id"] for r in config["effective"]}
    for row in rows:
        kind = category(row)
        if kind == "bt": continue
        assert row["status"] == "completed"
        path = Path(row["final_filepath"]).resolve()
        assert path.is_relative_to((work / "data/downloads").resolve())
        assert digest(path) == demo["ordinary_sha256" if kind == "file" else "media_sha256"]
    samples = [json.loads(line) for line in (work / "timeline.jsonl").read_text(encoding="utf-8").splitlines()]
    overlap, files, bt = growth_windows(samples, identities, [r["info_hash"] for r in demo["seasons"]])
    assert len(overlap) >= 3 and len(files) >= 3 and len(bt) >= 3
    active = {"starting", "downloading", "checking", "sharing", "stopping"}
    for sample in samples:
        tasks = sample.get("tasks") or []
        for kind, limit in (("bt",3), ("file",2), ("video",1)):
            assert sum(r["category"] == kind and r["status"] in active for r in tasks) <= limit
        assert sum(r["category"] == "bt" and r["status"] in active and r["phase"] == "checking" for r in tasks) <= 1
    rotation = rotation_receipt(samples, paused["id"])
    history = [(s["at"], next((r for r in s.get("tasks") or [] if r["id"] == paused["id"]), None)) for s in samples]
    assert max(r["attempt"] for at,r in history if r) == 1
    chosen_id = bt_rows[demo["seasons"][0]["info_hash"]]["id"]
    tracker = tracker_receipt(samples, chosen_id, config)
    for marker in ("magnet_metadata_before_selection", "restart_paused_checked", "rotation_ui"):
        value = read(work / (marker+".json")); assert value["kind"] == marker
    settings = read(work / "data/settings.json")
    assert settings["queue"]["mode"] == "independent" and settings["queue"]["bt"] == 3
    assert settings["queue"]["file"] == 2 and settings["queue"]["video"] == 1
    for log in work.glob("gui-*.log"):
        assert not re.search(r"TypeError:|ReferenceError:|Cannot read property|Binding loop|QML.*(Error|Warning)", log.read_text(encoding="utf-8", errors="replace"))
    result = {"status": "PASS", "candidate": str(candidate), "binding_sha256": args.binding_sha256,
        "timeline_sha256": digest(work / "timeline.jsonl"), "actual_three_engine_overlap": overlap,
        "two_http_growth_windows": files, "multiple_bt_native_growth_windows": bt,
        "rotation_checkpoint": rotation, "tracker_delete_resume_restart": tracker, "all_hashes": "PASS",
        "cleanup": "normal exits; zero Job children", "public_network": "PENDING; FIELD_VALIDATION=PARTIAL"}
    with (work / "verified.json").open("x", encoding="utf-8") as stream: json.dump(result, stream, indent=2)
    print(json.dumps({"status": "PASS", "evidence": str(work / "verified.json")}))


if __name__ == "__main__": main()
