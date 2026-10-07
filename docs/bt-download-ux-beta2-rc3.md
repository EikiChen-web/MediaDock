# MediaDock v0.3.0-beta2 RC3 workspaces and queues

Development baseline: `2c489603df4e0ec68ed7bf45509ec45648c9c62f`.
The RC1/RC2 candidates and historical evidence remain frozen. Version stays
0.3.0-beta2 and IPC stays protocol 3.

Video, ordinary HTTP files, and BT/Magnet have persistent, independent
workspaces. Navigation preserves the three models, inputs, selection, and
running tasks. Each workspace lists only its own engine. Start all, immediate
import, and clear completed act on that workspace's queue. Global defaults
have one editor in Settings; task settings retain their task/session/revision
binding and stopped-writer requirements.

`workspace_coordinator.DownloadCoordinator` coordinates persistence, engine
routing, aggregate counters, updater gates, and safe application exit. Its
VideoQueue, HttpQueue, and BtQueue each own their task order, active set,
concurrency cap, scheduler, and wait reasons. The existing video process
coordinator remains the video engine. Legacy shared settings migrate internally
to independent policy; they do not impose a second application concurrency cap.
BT profile transitions and peerless rotation affect only BtQueue. Lowering a
cap retains healthy active writers and blocks new admissions until convergence.

Database schema 5 adds stable `engine` and `queue_kind` columns. The idempotent
migration maps legacy media to video, aria2_http to HTTP, and libtorrent_bt to
BT without changing task IDs, paths, raw resume identities, or downloaded files.

Updater replacement and normal exit request safe stopping from all three
queues and wait for engine/process confirmation. Uncertain stopping retains
the gate and task identities. A close event reentered while draining is rejected;
only completed safe exit permits closing.

Settings is a resizable, saved, screen-clamped window. Its header and action
footer are outside the scrolling body. Long Downloads, BT/Magnet, and Video
pages can reveal their last settings completely above the footer, with room
reserved for the scrollbar. Keyboard focus reveals the focused field. Mouse
wheel and touchpad pixel scrolling are tested through Qt events. Tracker source
lists have their own bounded viewport.

HTTP task settings support stopped-task speed and connection edits with exact
integer validation at the QML boundary. Creation-bound output/resume directories
remain read-only under the existing contract. Explicit global route adoption
checks the confirmed configuration revision and resolves the task URL, retaining
the loopback-direct rule. BT Tracker stable row identity, selection, revision,
private readonly behavior, and unknown-Magnet consent remain unchanged.

The RC3 source gate uses owned loopback fixtures: peerless Season-0, four
healthy seasons, two HTTP tasks, and one video task. It measures simultaneous
payload, navigation continuity, BT profile isolation, fresh-generation rotation,
BT 3->4->3 admission, payload hashes, persisted recovery, and normal process
cleanup. After separate package/binding verification, the same source-GUI gate
can exercise the verified packaged BT host.

The visible Windows matrix measures DPR 1/1.25/1.5 and Light/Dark. It sizes the
native windows for 1366x768 and 1920x1080 and explicitly emulates their available
areas; it does not claim to change the desktop display resolution. Captures and
geometry receipts include the three long-page bottoms. Final PASS requires no
QML warnings after scene disposal and safe process cleanup.

Candidate construction uses a fresh RC3 directory and records the exact clean
commit, tracked raw-source snapshot, GUI/host bytes and SHA256, manifest, and
inventory. The launcher validates the complete binding before starting an
isolated demo. `HUMAN-SANITY.txt` contains raw fixture paths/URLs/Magnets and
exactly eight RC3 checks, plus same-demo reopen and stop commands.

Human sanity remains `NOT_EXECUTED`. Automatic checks do not grant human
acceptance, a tag, archive replacement, push, or release.
