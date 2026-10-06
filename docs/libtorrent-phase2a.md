# Phase 2A: native BT host and application prototype

Baseline: tag v0.2.0-beta1, commit aec29a2c6dea86135ffac156f185209cd65c576e.
Branch: feature/libtorrent-bt. No commit, tag, archive, push or released-package mutation.

## Dependency and build identity

CPython 3.12.14 x64 / cp312-cp312-win_amd64, libtorrent wheel 2.1.1,
runtime 2.1.1.0, existing Nuitka 4.1.3 and MinGW toolchain.
The isolated native environment is .cache/bt2a/venv; the GUI environment does
not import libtorrent. The official PyPI wheel hash verifies integrity against
PyPI metadata; it is not an upstream signature.

Exact wheel URL/hash, native extension identity, DLL origins and build inputs
are in libtorrent-native-lock.json. The upstream BSD license is retained in
libtorrent-COPYING.txt. The complete 19-file standalone host inventory is
libtorrent-host-files.json.

Final R2 host: .cache/bt2a/productionbuild6/bt_host.dist/BtEngineHost.exe
Size: 7678976 bytes.
SHA256: e38201f8ecc4e9a2322ebd4ff3c267bdb1355bc3fa773bdbf3ccd66543a83eb6.
The build records all source Python paths/hashes before and after compilation,
the build script and native extension, plus the compiler report. It bundles the
CPython runtime and native dependencies; it was executed with an isolated CWD
and without development PYTHONPATH. No DLL was installed into the system.

## Production wiring

Main.qml -> AppBackend BT controller/file model -> BtEngine ->
DownloadEngineRouter / TaskQueue -> BtProcess -> private pipe -> BtEngineHost.
The normal router still defaults legacy records to yt-dlp and routes aria2_http
unchanged. Unknown/conflicting engine identities fail explicitly.
The dependency probe and verification seeders are test fixtures only.

One managed host/session per application data root is protected by ownership
and a host lock. The GUI owns Queue, DB and QAbstractItemModels; queued Qt signals
deliver worker results. Only the child imports native libtorrent. Child process
Job ownership, output consumption, bounded JSON framing (4 MiB), queues (64),
timeouts, request/task/attempt/generation IDs and stale-result guards apply.
Missing native dependencies do not prevent old GUI engines from loading.

An accepted add whose response is lost is queried by task/content identity
before any retry. Editing the displayed torrent/magnet or network choice invalidates
any ready preview and disables enqueue until metadata is read again.
Stop convergence also checks the owned host before escalation.
EOF/diagnostics/close record observed exit codes; an exited host cannot retain a
running diagnostic state, while specific protocol/shutdown reasons are preserved.
Host failure marks BT tasks as requiring recovery; it does not kill the other
engines. Diagnostics retain safe PID/exit/reason fields, not native external
error text, personal paths, peer lists or tracker credentials.

## Identity, metadata and files

One torrent is one Task and one file tree. raw_options.bt schema 1 retains
v1/v2 identities, selected native file indices/priorities, fixed managed root,
policy, resume generation and counters. Hybrid aliases are checked both before
and after native metadata arrives; a second writer is rejected.

Metadata has one bounded, cancellable discovery slot. It uses upload_mode,
default_dont_download, disabled auto management and zero file priorities before
Queue grants payload. It writes only to its separate metadata area. A-to-B,
dialog closure, updater exclusion and shutdown invalidate late results.

The native parser handles bencode/torrent/magnet. Original metadata paths and
native-normalized paths are checked for traversal, absolute paths, ADS,
reserved names, case/NFC conflicts and ancestor collisions. Reparse points and
nonlocal target drives are rejected. Limits are 2 MiB metadata and 10000 files.
Each task reserves a fresh marked root and cannot adopt unknown existing data.
The virtual file model supports directories, selection and normal/high priority;
pad files are excluded, and empty/zero-byte selections cannot complete.
Unselected boundary pieces may use the native partfile; this is not a promise
that no bytes associated with an unselected file can ever be received.

## Queue, checking, completion and recovery

Preview -> waiting for selection -> pending -> checking -> downloading ->
selected content completed. Sharing is explicit; paused and failed are distinct.
Checking, downloading and manual sharing occupy global Queue slots.
Pause/remove receipt must confirm native stop before releasing the slot.

Every add waits for initial torrent_checked, then forces a fresh disk recheck,
waits for that second checked alert and confirmed file priorities, then releases
upload_mode/connects explicit peers. This ordering is required by the locked
native version: force_recheck during checking_resume_data is ignored.

Completion requires a valid selected set, checked content, confirmed priorities,
native selected completion and no task error. A stop/save/remove receipt then
confirms delivery; disk or checkpoint errors cannot become completed tasks.
Partial completion is labeled selected completion, not full seeding.
Manual sharing keeps the task active; stopping sharing removes the handle.
Download/upload limits are native byte-rate limits, not a misuse of zero as
upload prohibition. BT may upload while downloading.

Pausing waits for pause and resume-save alerts, fsyncs a unique temporary
checkpoint, atomically commits it and only then removes the handle. Failed saves
preserve the last valid checkpoint. Resume inputs have paths, mappings, peers,
trackers and unsafe flags replaced from controlled task state. Missing/corrupt
resume does not truncate existing content. Restored unfinished or sharing tasks
remain paused and do not create a host until explicit user action.

## Network boundary

Loopback is the default. Public operation requires explicit BT direct selection;
HTTP proxy settings are not a BT proxy or privacy guarantee. Unsupported proxy
modes fail closed. DHT/bootstrap, LSD, PEX, UPnP, NAT-PMP and web seeds are disabled.
Only controlled loopback tracker/peers were used for acceptance fixtures.
Private torrents do not enable public discovery. No global networking setting,
firewall, ACL, PATH, registry or existing bundled tool was changed.

## Executed evidence

Evidence is retained under .cache/bt2a; directories below contain result.json
unless otherwise stated.

| Evidence | Actual result |
| --- | --- |
| source3 / packaged1 | Dependency source and first standalone fixture: real 2 MiB transfer, metadata payload zero, SHA256, normal exit |
| proto2 / protov1 / protov2 | Hybrid/v1/v2 magnet metadata and selected transfer, checkpoint/restart, no full-seed claim |
| protolong1 | 88.328 seconds of actual payload growth, final SHA256 and restart PASS |
| lifecycle3 | v1 single/v2 and hybrid multiple files, aliases, corrupt data and resume recovery, strong-kill recovery, actual sharing to second leecher |
| faults4 | Lost add/stop reply convergence, tracker refusal, real isolated disk failure, malicious paths and oversized metadata |
| productionpackaged3 | Final productionbuild4 host: real magnet, selection, SHA256, checkpoint/restart and normal exits |
| guigate5 | Real AppBackend/QML/Queue with final host, pause/GUI close/restart/resume; 64.703 seconds payload growth; maximum Qt heartbeat gap 0.047 seconds |
| isolation3 | BT/aria2/yt-dlp all transferred bytes concurrently; killing BT failed only BT; unchanged aria2 PID and both old engines completed matching SHA256; cleanup checked |
| full4.xml | 704 passed, 1 expected skip (explicit public HTTPS gate), 510.73 seconds |
| PowerShell | 20 passed with isolated TEMP/data |
| demo/gui-launch-result.json | Final host4 command: actual visible Qt window, PID/creation-bound normal close; source/offscreen smoke exit 0 |
| BT Qt tests | Light/Dark dialogs, details, stale callbacks, updater worker gate, model ownership and diagnostics included in full pytest |

Actual deterministic content SHA256:
- Selected 2056192-byte fixture: 774b7d5b17434bab11eadf0b23c3588409ca81ef4124c2a7deee1586fdfc6d9e.
- 1028096-byte file: 08e33aedf25337c87eb15e08c32a58f6f4caa21fe073d00b53014c57f8d148e0.
- 524288-byte file: 33bc8aab40703678c3ebe94d2dd8f2afff285dd901f9234e841e4679f8204fd5.
- Production sharing uploaded 1556480 bytes to an independent leecher.
- Corrupted downloaded data caused 16384 bytes to be fetched again before SHA256 matched.

Earlier failing runs remain available. In particular, full1's unchanged aria2
invalid-EXE test blocked in Win32 CreateProcess inside the sandbox; a same-test
control outside the sandbox passed in 0.36 seconds. Final full4 ran outside that
sandbox with isolated project TEMP/data, without source or system-policy changes.
Earlier real native failures led to the two-phase recheck gate, safe torrent
entry serialization, stable peer endpoint persistence and disk-error completion
exclusion; they were reproduced and the corresponding gates rerun.
Final independent blocker review found and closed stale displayed-input/preview
identity and exited-host diagnostic-state defects (17 focused tests passed).
The first visible-window checks followed a Windows venv launcher PID instead of
the actual Qt child. A PID control reproduced the distinction; the reviewed demo
bootstrap now emits the actual child PID/creation and the visible-window gate passed.
Final guigate4/isolation2 invocations mistakenly used the native-only environment
and failed with missing PySide6 before application startup. The existing GUI venv
was import-checked; fresh guigate5/isolation3 passed. No dependency was installed
into either environment to mask that invocation error.

## Reusable local GUI demo

Working directory: D:\Codex\MediaDock.
Workspace: .cache/bt2a/demo (separate history, settings and downloads).
The independent persistent seeder serves only generated 32 MiB large.bin and
1028096-byte small.bin on loopback. Fixed peer/tracker ports are retained in
endpoints.json across stop/start. The seeder survives GUI exit for restart tests.
status.json records its PID, creation time, heartbeat and expected content hashes.

Start/reuse the seeder:

    .\.venv\Scripts\python.exe -B scripts\bt_demo.py start

Launch the source GUI using the validated standalone host:

    .\.venv\Scripts\python.exe -B scripts\bt_demo.py gui --host .cache\bt2a\productionbuild6\bt_host.dist\BtEngineHost.exe

Torrent: D:\Codex\MediaDock\.cache\bt2a\demo\MediaDock-local-demo.torrent.
Magnet: D:\Codex\MediaDock\.cache\bt2a\demo\magnet.txt.
Use the BT entry, keep loopback selected and choose the demo torrent or magnet.
Select only small.bin, set a modest rate, pause, close/reopen GUI and resume.
Then inspect selected completion/details and explicitly start/stop sharing.
Adding the same torrent/magnet again should identify the existing task.

Close the GUI normally, then end the persistent test seeder:

    .\.venv\Scripts\python.exe -B scripts\bt_demo.py stop

Stop binds PID plus creation time, asks that seeder to exit, waits for exit 0 and
its matching stopped receipt. Generated content and isolated history are retained.

## Scope and remaining acceptance

Full MediaDock candidate: NOT_BUILT. The sealed v0.2.0-beta1 EXE has no BT feature.
Public discovery/DHT/swarm compatibility and BT proxy/privacy: NOT_VALIDATED.
Automatic share ratio/time policy, sequential playback and complex live
selection changes are outside Phase 2A. This is a prototype handoff for manual
GUI acceptance, not a product release or a claim of public-network privacy.

Final directed blocker review: PASS, both identified findings corrected and
reviewed. No old test file or assertion was removed; 50 cases were added to the
654-pass baseline. Final git diff --check: PASS. Git status is intentionally
uncommitted (8 modified tracked files, 26 new files); the full list is saved at
.cache/bt2a/worktree-status.txt. Baseline tag/commit, sealed candidate/archive,
old archives and bundled tool identities were checked unchanged.

Original R1 handoff verdict: READY_FOR_BT_PROTOTYPE_GUI.
No commit, tag, archive or push was performed.

## R2 magnet demo correction

The original demo marked the generated torrent private. In pinned libtorrent
2.1.1, create_ut_metadata_plugin explicitly rejects a private torrent:
https://raw.githubusercontent.com/arvidn/libtorrent/v2.1.1/src/ut_metadata.cpp.
This prevents magnet metadata exchange even when the peer is reachable. The
generated demo is now non-private, with the same loopback-only bind/filter and
disabled DHT/LSD/PEX/bootstrap. Production upload logic was not changed.

Read-only diagnosis is retained in .cache/bt2a/magnetr2/diagnosis.json. After
starting the old demo, its live PID/creation, listeners, heartbeat, tracker peer,
torrent/magnet identity and generated-content hashes matched. Original host4
connected to that exact peer but had no metadata after 62 seconds, payload zero.
Matched native controls retained or removed only the private bit: private failed,
non-private succeeded. The frozen production source was unchanged during diagnosis.
The original stopped demo's files were retained; stale endpoints did not explain
the reproduced failure with the live seeder.

The native parser retains x.pe; the host explicitly calls connect_peer under the
existing network policy. Tracker discovery remains a second route. Metadata
flags still prevent payload. Safe diagnostics now retain task-relative create,
connect-call, peer-connect-alert and metadata-alert times, elapsed time, counts
and numeric errors. connect_notification is subscribed as required by the native
alert category. A later connection refusal with no current peer takes precedence
over a historical connect alert. The timeout remains 60 seconds; cancellation,
host failure and generation-safe Qt delivery remain distinct.

Each demo start/reuse now regenerates magnet.txt from the live seeder after
checking owned listeners, tracker, metadata and deterministic content. Atomic
status/endpoints/magnet receipts bind PID/creation and generation; a fresh nonce
acknowledges each reuse. A new seeder uses the project interpreter directly and
is killed/waited if startup verification fails. Short-lived gates use --reuse-only
so their kill-on-close Job cannot own the persistent seeder.

The UI describes sharing with zero rate and zero connected leechers as waiting
for a downloader. Connected seeds are shown separately; zero connections is also
legal. To generate real upload traffic, select only small.bin in one demo task,
complete it and click continue sharing. In another PowerShell, from the project:

    .\.venv\Scripts\python.exe -B scripts\bt_demo.py leecher

This validates the actual GUI PID/creation, its descendant host binary and owned
loopback listener, then reads only that demo's isolated task DB/managed metadata.
It disables trackers/webseeds/public discovery, connects only to the GUI host,
downloads small.bin in a fresh directory, checks SHA256 and exits. Do not share
two demo tasks simultaneously when using this optional helper. Stop sharing in
the GUI, close the GUI normally, then use the stop command above. Generated demo
data and old manual task history are retained; the corrected torrent has new
info-hashes, so paste the newly generated magnet rather than the old private one.

R2 evidence (under .cache/bt2a):

| Evidence | Result |
| --- | --- |
| magnetr2/diagnosis.json | Frozen-source A/B matched-private-bit diagnosis |
| r2magnetgate3/result.json | READY stale refresh; both valid, x.pe-only, tracker fallback; actual metadata alerts; every preview payload zero |
| r2magnetgate3 GUI | Same magnet through AppBackend/BtEngine/BtProcess; owner Qt thread; metadata in 0.360 s |
| r2magnetgate3 sharing | Idle zero-rate legal; actual GUI upload +1032192 bytes, peak 76057 B/s, leecher small.bin SHA256 matched |
| r2magnetgate3 stop | Live leecher heartbeat advanced while received bytes stayed 65527 across 3 s after drain; intentional Job cleanup |
| r2magnetgate3 timeout/cancel | Both endpoints invalid: peer_connect_failed at 60.203 s; cancellation PASS; all five hosts normal exit 0 |
| r2production2 | Host6 real selected 2056192-byte transfer, SHA256, checkpoint/restart PASS |
| r2unit6 | All 63 BT tests PASS, including Light/Dark QML, error precedence and stale generation |
| PowerShell | Fresh 20 passed |
| demo/gui-launch-result.json | Host6 visible GUI window and normal close PASS; source/offscreen smoke exit 0 |
| libtorrent-host-files.json | Final host6 inventory: 19/19 sizes and hashes match |

Generation 8a64be6e11204aa4b2a938e702ee9e5c used peer 127.0.0.1:12132 and
tracker 127.0.0.1:12135, with actual seeder PID 26240. Later starts may have a
new generation/PID; always use the regenerated files instead of copying this receipt.

Host6 build inputs describe its compilation-time source snapshot. The final GUI
timeout classifier changed afterward without changing the native host module.
The final GUI/tests/scripts source identity is independently recorded in
r2-final-source.json (157 files); this distinction is intentional.

Earlier R2 failures are preserved. gate1 passed magnet A/B/C but incorrectly
required a connected seed while idle sharing, and omitted the connect alert
category. gate2 passed transfer/sharing/stop but exposed error precedence after
a connection refusal. Corrected gate3 passed without increasing the timeout.
r2full1 passed 715 tests with 1 expected public-HTTPS skip before the final two
classifier cases.

Final stable-source suite r2full2.xml: **716 passed, 1 failed, 1 expected skip**
in 492.07 seconds. The failure is the unchanged
tests/test_aria2_hardening.py::test_stop_rpc_failure_is_local_and_retains_uncertain_slot[100]
at line 49: error_code was None instead of rpc_stop_uncertain. Independent review
identified the matching synchronization window: aria2's worker sets uncertain
before sending the queued Qt event that updates Queue.error_code, while the test
waits for the worker flag and immediately asserts Queue state. This is consistent
with the actual failure, but does not turn the failed gate into PASS. No aria2
product or test repair was made under this magnet-only scope, and no retry was
used to replace the failure.

R2 product/harness blocker-only review found no additional blocker. The native
magnet demo fix and its real A/B/C gates passed; the complete regression gate
remains failed. Final verdict: **BLOCKED**. The persistent demo seeder was stopped
with exit 0; all temporary host/leecher processes are closed and evidence retained.
HEAD remains aec29a2c6dea86135ffac156f185209cd65c576e; the worktree intentionally
contains 8 modified tracked and 30 untracked Phase 2A files. Frozen source identity
157/157 and git diff --check passed. Existing tools, sealed archives, candidate
and tags remain unchanged. No commit, full MediaDock candidate, tag, archive or push.

## Phase 2A acceptance closeout

The BLOCKED result above is the preserved historical R2 result, superseded by
the separately authorized test-only synchronization fix and fresh gates below.

Original R2 full gate failed because the test observed worker-side uncertain
before queued Queue state convergence. The product behavior was not changed.
Only tests/test_aria2_hardening.py gained an explicit wait for Queue.error_code
and a short synchronization comment; all assertions and original timeouts remain.
The previously failing parameter passed 20 consecutive independent runs, followed
by hardening 21/21 and targeted 143/143 (aria2 55, BT 63, Queue 25).

Final full suite: **717 passed, 1 expected skip**, 509.17 seconds. PowerShell:
20 passed. Light/Dark QML, source/offscreen, visible GUI, diff check and independent
blocker review: PASS. Fresh receipts are in .cache/bt2a/r2sync1; r2full2.xml remains
unchanged with its original failure. Host6 was not rebuilt or modified.

The user subsequently confirmed **Phase 2A GUI R2 PASS**, including magnet,
selection, pause/recovery and real sharing, and authorized the Phase 2A commit.
Phase 2A is accepted. Public discovery, SOCKS5 and full bundled-host packaging
remain Phase 2B work and are not claimed by this closeout.
