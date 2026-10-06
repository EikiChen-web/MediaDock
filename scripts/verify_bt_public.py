"""Bounded official Ubuntu sample; partial verified pieces, never a full ISO claim."""
from __future__ import annotations
import argparse
import ctypes
from ctypes import wintypes
import hashlib
import ipaddress
import json
from pathlib import Path
import subprocess
import struct
import sys
import time
from urllib.parse import parse_qsl, urlencode, urlsplit
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
from bt_network_fixture import Socks
from mediadock.core.bt_network import new_profile
from mediadock.core.bt_transfer import make_bt_task
from mediadock.services.bt_process import BtProcess
from mediadock.services.owned_process_job import OwnedProcessJob

SOURCE = "https://releases.ubuntu.com/24.04/ubuntu-24.04.4-live-server-amd64.iso.torrent"
TRACKER = "https://torrent.ubuntu.com/announce"


class PublicUnavailable(Exception):
    pass


def finish_job(job, process, terminate):
    kernel = job.kernel
    kernel.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
    kernel.QueryInformationJobObject.restype = wintypes.BOOL
    kernel.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel.TerminateJobObject.restype = wintypes.BOOL
    def count():
        buffer = ctypes.create_string_buffer(48)  # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
        if not kernel.QueryInformationJobObject(job.handle, 1, buffer, len(buffer), None):
            raise ctypes.WinError(ctypes.get_last_error())
        return struct.unpack_from("<I", buffer.raw, 40)[0]
    initial = count()
    drain_started = time.monotonic()
    if not terminate:
        while count() and time.monotonic() - drain_started < 5:
            time.sleep(.01)
    remaining = count()
    if terminate or remaining:
        if not kernel.TerminateJobObject(job.handle, 1):
            raise ctypes.WinError(ctypes.get_last_error())
    deadline = time.monotonic() + 10
    while count():
        if time.monotonic() > deadline:
            raise TimeoutError("Public Job did not empty")
        time.sleep(.05)
    process.wait(timeout=5)
    return {"active_at_process_exit": initial, "drain_seconds": time.monotonic() - drain_started,
            "active_before_cleanup": remaining, "active_after_cleanup": 0, "terminated": terminate or bool(remaining)}


class OfficialTargets:
    def __init__(self, address):
        self.address = address

    def get(self, endpoint):
        host, port = endpoint
        if endpoint == ("torrent.ubuntu.com", 443):
            return self.address, 443
        try:
            ip = ipaddress.IPv4Address(host)
        except ValueError:
            return None
        if ip.is_global and 0 < port < 65536:
            return host, port
        return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True)
    parser.add_argument("--mode", choices=("direct", "socks5"), required=True)
    parser.add_argument("--host")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--check-lifecycle", action="store_true", help="No network: qualify the owned worker exit accounting")
    args = parser.parse_args()
    if not args.id.isalnum():
        raise ValueError("New alphanumeric ID required")
    if not args.worker:
        result_path = ROOT / ".cache/bt2b" / args.id / "result.json"
        if result_path.parent.exists():
            raise FileExistsError("Fresh public evidence directory required")
        # Use the actual runtime, not a venv redirector. Worker cannot import the
        # native library or spawn children until this private pipe grants GO.
        process = subprocess.Popen([str(ROOT / ".runtime/python/python.exe"), "-I", "-B",
            str(Path(__file__).resolve()), *sys.argv[1:], "--worker"],
            cwd=ROOT, stdin=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            job = OwnedProcessJob(process)
        except Exception:
            process.kill()
            process.wait(timeout=10)
            raise
        try:
            process.stdin.write(b"GO\n")
            process.stdin.flush()
            process.stdin.close()
            code = process.wait(timeout=360)
            cleanup = finish_job(job, process, False)
            supervisor = {"exit_code": code, "hard_timeout": False, "cleanup": cleanup}
            if cleanup["active_before_cleanup"]:
                code = 1
                supervisor["status"] = "FAIL"
        except subprocess.TimeoutExpired:
            cleanup = finish_job(job, process, True)
            code = 1
            supervisor = {"exit_code": process.returncode, "hard_timeout": True, "cleanup": cleanup,
                          "status": "FAIL", "reason": "hard_wall_deadline"}
        finally:
            job.close()
            if not process.stdin.closed:
                process.stdin.close()
        result_path.parent.mkdir(parents=True, exist_ok=True)
        with result_path.with_name("supervisor.json").open("x", encoding="utf-8") as stream:
            json.dump(supervisor, stream, indent=2)
        if code:
            raise RuntimeError("Public worker failed; see retained evidence")
        return
    if sys.stdin.buffer.readline(4) != b"GO\n":
        raise RuntimeError("Worker requires private parent authorization pipe")
    if args.check_lifecycle:
        print("Lifecycle control: actual runtime worker received GO; no network or native imports", flush=True)
        return
    sys.path.insert(0, str(ROOT / ".cache/bt2a/venv/Lib/site-packages"))
    import libtorrent as lt
    work = ROOT / ".cache/bt2b" / args.id
    work.mkdir(parents=True, exist_ok=False)
    result = {"status": "RUNNING", "source": SOURCE, "tracker": TRACKER,
        "mode": args.mode, "budget": {"seconds": 360, "download_bytes": 256 * 1024**2, "upload_bytes": 32 * 1024**2},
        "full_file_hash": "NOT_EXECUTED", "observability": "OBSERVABILITY_LIMITED: application counters and controlled proxy only; no OS-wide packet claim"}
    owner = proxy = None
    active = None
    started = time.monotonic()
    samples = []
    try:
        # Metadata only, fixed official HTTPS URL, no environment HTTP proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(SOURCE, timeout=20) as response:
                if urlsplit(response.url).scheme != "https" or urlsplit(response.url).hostname != "releases.ubuntu.com":
                    raise ValueError("Unexpected metadata redirect")
                data = response.read(1024**2 + 1)
        except OSError as error:
            raise PublicUnavailable("metadata_fetch_" + type(error).__name__) from error
        if len(data) > 1024**2:
            raise ValueError("Torrent metadata budget exceeded")
        (work / "official.torrent").write_bytes(data)
        info = lt.torrent_info(data)
        assert info.num_files() == 1 and not info.priv()
        fields = [(k,v) for k,v in parse_qsl(urlsplit(lt.make_magnet_uri(info)).query) if k in ("xt", "dn")]
        magnet = "magnet:?" + urlencode([*fields, ("tr", TRACKER)])
        result.update(torrent_bytes=len(data), torrent_sha256=hashlib.sha256(data).hexdigest(),
                      info_hash=str(info.info_hashes().v1), file_bytes=info.total_size(),
                      original_trackers=[entry.url for entry in info.trackers()])
        if args.mode == "socks5":
            # DNS belongs to this proxy fixture, in a bounded child; the host
            # must send a domain ATYP request and cannot receive this mapping.
            try:
                dns = subprocess.run([str(ROOT / ".runtime/python/python.exe"), "-I", "-B", "-c",
                    "import socket,json; print(json.dumps(socket.gethostbyname('torrent.ubuntu.com')))"],
                    capture_output=True, text=True, timeout=15, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
            except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
                raise PublicUnavailable("proxy_dns_" + type(error).__name__) from error
            address = json.loads(dns.stdout)
            proxy = Socks(OfficialTargets(address), source=None)
            profile = new_profile("socks5", consent=True, proxy_host="127.0.0.1", proxy_port=proxy.port)
        else:
            profile = new_profile("direct", consent=True, dht=True, pex=True, udp_tracker=True)
        command = [str(Path(args.host).resolve())] if args.host else [str(ROOT / ".cache/bt2a/venv/Scripts/python.exe"), "-B", "-m", "mediadock.bt_host"]
        owner = BtProcess(command, work / "owner", source_root=None if args.host else ROOT / "src")
        owner.request("hello")
        owner.request("preview", "abc", 1, {"network": args.mode, "profile": profile, "magnet": magnet})
        active = ("abc", 1)
        deadline = min(started + 300, time.monotonic() + 100)
        metadata = None
        while time.monotonic() < deadline:
            s = owner.request("status", *active)
            assert s["payload"] == 0 and s["uploaded"] < 16 * 1024**2
            if s["protocol_download"] >= 64 * 1024**2:
                raise PublicUnavailable("preview_conservative_byte_budget")
            if s["error"]:
                raise RuntimeError(s["error"])
            samples.append({k:v for k,v in s.items() if k != "metadata"})
            if s["metadata"]:
                metadata = s["metadata"]
                break
            time.sleep(.25)
        result["preview"] = samples[-1]
        if metadata is None:
            raise PublicUnavailable("metadata_deadline")
        assert metadata["hashes"].get("v1") == result["info_hash"]
        result["preview_stop"] = owner.stop_converged(*active)
        assert result["preview_stop"]["stopped"]
        active = None
        task = make_bt_task(metadata, str(work), [4], args.mode, down_limit=256 * 1024, up_limit=32 * 1024)
        owner.request("add", task["id"], 1, {"network": args.mode, "profile": profile, "bt": task["raw_options"]["bt"]})
        active = (task["id"], 1)
        deadline = min(started + 300, time.monotonic() + 120)
        stop_reason = "payload_deadline"
        while time.monotonic() < deadline:
            s = owner.request("status", *active)
            samples.append({k:v for k,v in s.items() if k != "metadata"})
            if s["error"]:
                raise RuntimeError(s["error"])
            before = result["preview_stop"]["traffic"]
            if s["payload"] + s["protocol_download"] + before["download"] >= 64 * 1024**2 or s["uploaded"] + before["upload"] >= 16 * 1024**2:
                stop_reason = "conservative_byte_budget"
                break
            if s["downloaded"] >= 4 * info.piece_length():
                stop_reason = "verified_piece_target"
                break
            time.sleep(.25)
        result["transfer"] = s
        result["stop"] = owner.stop_converged(*active)
        active = None
        assert result["stop"]["resume_saved"]
        checkpoint = owner.root / "resume" / profile["id"] / profile["generation"] / (task["id"] + ".resume")
        params = lt.read_resume_data(checkpoint.read_bytes())
        target = Path(task["raw_options"]["bt"]["root"]) / metadata["files"][0]["path"]
        proofs = []
        if target.is_file():
            with target.open("rb") as stream:
                for index, present in enumerate(params.have_pieces):
                    if present:
                        stream.seek(index * info.piece_length())
                        piece = stream.read(info.piece_size(index))
                        expected = bytes(info.hash_for_piece(index)).hex()
                        actual = hashlib.sha1(piece).hexdigest()
                        assert len(piece) == info.piece_size(index) and actual == expected
                        proofs.append({"piece": index, "bytes": len(piece), "sha1": actual})
        result.update(pieces=proofs, stop_reason=stop_reason)
        totals = {key: result["preview_stop"]["traffic"][key] + result["stop"]["traffic"][key]
                  for key in ("download", "upload", "payload_download", "payload_upload")}
        result["final_traffic_after_pause"] = totals
        assert totals["download"] + len(data) < 256 * 1024**2
        assert totals["upload"] < 32 * 1024**2
        result["https_tracker_reply"] = any(v["tracker_state"] == "ok" for v in samples)
        if proxy:
            tracker_records = [r for r in proxy.records if r["command"] == 1 and r["host"] == "torrent.ubuntu.com"]
            assert tracker_records and all(r["atyp"] == 3 for r in tracker_records)
            assert not proxy.udp_datagrams
            if proofs:
                assert sum(r["remote_bytes"] for r in proxy.records if r["command"] == 1) >= s["payload"]
        result["status"] = "PASS" if proofs and result["https_tracker_reply"] else "PENDING_PUBLIC_NETWORK_GATE"
    except PublicUnavailable as error:
        result.update(status="PENDING_PUBLIC_NETWORK_GATE", stop_reason=str(error))
    except BaseException as error:
        result.update(status="FAIL", failure=type(error).__name__ + ": " + str(error))
        raise
    finally:
        if owner:
            try:
                if active:
                    result["stop"] = owner.stop_converged(*active)
                owner.close()
                result["host"] = owner.diagnostics()
                if result["host"]["exit_code"] != 0 or result["host"]["exit_reason"] != "normal_close":
                    result["status"] = "FAIL"
            except Exception as error:
                owner.close()
                result.update(status="FAIL", cleanup_error=type(error).__name__)
        if proxy:
            try:
                proxy.close()
                assert not proxy.udp_datagrams
            except Exception as error:
                result.update(status="FAIL", proxy_cleanup_error=type(error).__name__)
            result["proxy"] = proxy.records
            result["proxy_udp_datagrams"] = proxy.udp_datagrams
        final_receipts = [result[k]["traffic"] for k in ("preview_stop", "stop")
                          if k in result and "traffic" in result[k]]
        if final_receipts:
            totals = {key: sum(r[key] for r in final_receipts)
                      for key in ("download", "upload", "payload_download", "payload_upload")}
            result["final_traffic_after_pause"] = totals
            if totals["download"] + result.get("torrent_bytes", 0) >= 256 * 1024**2 or totals["upload"] >= 32 * 1024**2:
                result.update(status="FAIL", byte_budget_exceeded=True)
        result["elapsed_seconds"] = time.monotonic() - started
        if result["elapsed_seconds"] > 360:
            result.update(status="FAIL", time_budget_exceeded=True)
        result["samples"] = samples
        (work / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=True), encoding="utf-8")
        print(json.dumps({"status": result["status"], "evidence": str(work)}), flush=True)
    if result["status"] == "FAIL":
        raise RuntimeError("Public gate failed")


if __name__ == "__main__":
    main()
