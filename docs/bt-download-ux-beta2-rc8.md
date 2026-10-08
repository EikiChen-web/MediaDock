# Beta2 RC8 stability work

Baseline: `531b01282b15249a1c051095229d18e5428021d2`.
Version remains `0.3.0-beta2`; IPC remains 3; dependency pins remain unchanged.
Status: SOURCE_GATES_PASS_PACKAGED_GATES_PENDING. This document is not a
real-task acceptance PASS. Candidate measurements and handoff will be retained
in the independent RC8 delivery evidence root after the frozen build.

## Directed diagnosis

The original RC7 data root was opened only through a read-only, immutable SQLite
connection. Its database SHA256 was unchanged. No original task was started,
paused, resumed or removed. The persisted BT task had 47 files, 163 original
Trackers and 916455424 downloaded bytes. The user's public transfer evidence
does not establish full RC7 acceptance.

`rc8basesrc1009c` used an independent 47-file/167-original-Tracker fixture. Two
BT writers each transferred 1622016 bytes. A following actual UI operation
timed out; 21 WM_NULL probes exceeded their 500 ms bound. Maximum observed Qt
event-loop lateness was 2853 ms, and maximum BT callback duration was 235 ms.
Normal GUI and fixture exits were 0, with no remaining Job members. This run
did not reach the three-engine/Tracker interaction scene.

`rc8basepkg1009a` used the complete frozen RC7 MediaDock.exe and its bundled
Host, not the source GUI. BT/HTTP/video bytes grew concurrently. Opening task
settings and invoking the Tracker tab caused a 25-second UIA timeout. There
were 77 window-probe timeouts and 52 Windows hung-window observations. Normal
close did not finish in 35 seconds. Only the owned diagnostic Job was forcibly
cleaned, and its remaining member count became zero. This is a failed baseline,
not a successful shutdown gate.

`rc8basesrc1009d` reproduced that scene with the source GUI and packaged Host.
Qt event-loop lateness reached 17447 ms. Repeated blocking samples identify
global stateChanged delivery, taskTrackers, configuration and status_rows,
including unrelated HTTP and video progress callers. Database writes in this
natural reproduction were at most approximately 16 ms. TaskListModel reset
counts were initialization only; its existing incremental updates are retained.

The causal chain is excessive cross-workspace notifications followed by repeated
full Tracker projection/Qt variant conversion and replacement of the QML array
model. The original ListView was virtualized, but replacing its entire array
discarded the benefit of stable row identities. Expensive notifications outran
ordinary event processing. The isolated database-lock control is a separate
diagnostic condition and must not be described as the user's natural cause.

Original bounded aria2 evidence separately records tellStatus/getSessionInfo
read timeouts while the daemon was alive, followed by owner_force_terminate
with one active task. The old supervisor promoted a temporary control-plane
failure into shared-daemon termination. The old resume path could initiate a
stop recheck but discarded the user's continuation intent, requiring a second
click after positive confirmation. These observations do not establish CDN
failure or aria2 data-plane corruption as the first cause.

## Bounded changes under verification

- Dedicated Tracker notifications, a single background projection worker,
  visibility gating and task/generation/revision guards.
- Task rows bind accessibility visibility to their actual ListView viewport;
  each workspace exposes a stable accessible viewport identity. The visible
  rendering and queue model are unchanged. A zero-payload workspace-switch
  control demonstrated that an otherwise visible cached row had remained
  accessibility-ignored; the explicit binding restored its UUID in the native
  tree. This is a separate automation/accessibility finding, not the cause of
  the original notification-driven GUI freeze.
- Native QAbstractListModel rows updated and moved by stable Tracker ID;
  original tier, source and error information remain available.
- Coalesced global progress notifications and narrow count/identity projections;
  the existing three queues and incremental task model remain authoritative.
- Control-plane timeout keeps the shared aria2 daemon alive. Stop confirmation
  requires the same GID and a known inactive state, process death or a positively
  identified missing GID. Uncertain writers retain their files and slots.
- An explicit continuation intent waits for stop confirmation and re-enters the
  existing Queue admission path; pause/cancel revoke it. No second writer is
  admitted before confirmation. Normal error causes remain distinct from stop
  uncertainty.
- The ordinary window-close path now polls stop and cleanup asynchronously.
  Native cleanup and database checkpoint run off the Qt owner thread; a pending
  or failed confirmation retains the close gate. A live checkpoint cannot be
  replaced during retry, and new/late analysis cannot start behind that gate.
- HTTP task details distinguish transfer errors, control-plane timeouts,
  unavailable daemon and pending stop confirmation. Diagnostic codes are bounded
  and exclude free-form URL, cookie and token material.

## Evidence and remaining gates

Read-only evidence: `.cache/btux/rc8-readonly1009a/result.json`.
Natural baseline receipts: `.cache/btux/rc8basepkg1009a/result.json`,
`.cache/btux/rc8basesrc1009c/result.json`,
`.cache/btux/rc8basesrc1009d/result.json` and its `profile.json`.

Initial UI/queue regressions: 50 passed. Projection/Tracker/actual aria2 targeted
regressions: 34 passed. A broad development run passed 1143 tests with one skip;
it preceded the last checkpoint/error-detail increment and is not the final
source gate. The final increment passed 47 targeted tests. PowerShell passed
20 checks. Independent read-only product/security and script reviews passed
after their concrete findings were repaired and relevant checks rerun.

The isolated `rc8fixsrc1009a` through `rc8fixsrc1009j` driver failures remain
failures. They identified incomplete virtualized-card positioning, ineffective
Qt UIA tab selection/focus, and a cached accessibility-ignored row after
workspace switches. Successful Invoke/Select receipts alone were not accepted
as page or row selection. The driver now uses actual owned mouse delivery for
tabs/Tracker rows, requires visible real delegates and selection, and validates
the complete UUID-bound button against its unique queue viewport. The source
observer records real QML page/model state without querying internal accessible
interfaces during measured stress. Zero-payload identity controls
`rc8identity1009b/c` isolate the row issue and its repair; those controls are not
three-engine pressure gates. All these evidence roots are retained.
`rc8fixsrc1009k` passed the complete source GUI + frozen packaged Host lane:
180 seconds, 17 interaction cycles and 280 actual UI actions. BT, HTTP and
video bytes grew; the four BT writers survived 3 -> 4 -> 3 with unchanged
attempt/profile generation. Rapid HTTP primary clicks stopped and safely resumed
the same GID. Both GUI processes and the fixture exited normally with zero Job
residue. Reopening the same database preserved all six tasks without automatically
starting them; subsequent GUI recovery completed all 53 BT files, HTTP and video,
and every expected SHA256 matched.

Window probes recorded p95 16 ms, p99 47 ms and maximum 79 ms, with zero
500-ms probe timeouts and zero Windows hung observations. The retained running
Qt observation snapshot (`profile-under-load-later.json`) contains 1415 timer
samples and 16 task-settings opens: the first startup lateness was 947 ms;
subsequent maximum lateness was 72 ms, and pending queue-event peak was zero.
BT apply maximum was 78 ms, compared with the natural baseline's 438 ms.
Tracker model resets were zero; task-model resets were initialization only.
This snapshot is not the full two-process final Qt trace: the initial observer
overwrote its live file on reopening. Future source runs preserve each process's
raw observation before relaunch; full packaged measurements use external window
and process probes and do not import the source observer.

Final stable full pytest passed 1148 tests with one skip in 826.22 seconds;
the skipped public HTTPS gate requires explicit separate public-network
authority (`test_aria2_https_live.py`). The targeted final increment passed
47 tests, and PowerShell passed 20 checks. Complete new candidate long
Dark/Light stress and the fixed launcher remain pending. The 900-second
packaged lane uses larger owned
payloads and verifies actual byte growth of all three engines after every
interaction cycle; completion checks retain the original 53-file hash gate.

NETWORK_FIELD_VALIDATION=PARTIAL. No additional public-network protocol claim,
SOCKS UDP, IPv6/uTP or web seed support is introduced. Historical candidates,
sealed assets and evidence roots remain protected. No tag, archive, push or
GitHub Release is authorized.

### Packaged measurement increment

The first RC8 package (`uxrc8stab1009a`) and its failed Dark pressure receipt
remain frozen. `rc8packdark1009a` stopped on an ambiguous whole-window scrollbar
locator after six growing cycles; its 770 window samples had maximum 63 ms,
zero timeouts and no hung observations, with normal GUI/fixture exit and zero
Job residue. This is a FAIL, not the 900-second packaged gate.

The separate `rc8scrolltrace1009a` diagnostic retained 16 growing cycles and
258 actions. All recorded scroll discoveries had one match, but the Tracker
viewport itself was unavailable to UIA: the driver used a reusable row as an
anchor. It failed on actual row-selection verification before the next scroll;
click coordinates were not logged, so clipped-row selection and loss of product
selection cannot be distinguished from that receipt. Its 1567 window samples
had maximum 47 ms, zero timeouts/hung observations and normal zero-residue
cleanup. Extra accessibility queries make it diagnostic evidence only.

The bounded increment exposes the actual Tracker viewport with a stable
accessible ID, exposes selection by Tracker identity, and binds virtual-row
accessibility to the active page and viewport. The driver searches scrollbar
descendants of that viewport, chooses a fully visible row, rechecks bounds,
records its identity/coordinates and verifies that exact identity is selected.
It no longer substitutes an arbitrary reusable row for the viewport. Qt's
[Accessible API](https://doc.qt.io/qt-6.11/qml-qtquick-accessible.html) provides
the identifier and selection properties; installed Qt remains unchanged.

Light/Dark mouse-selection regressions exercise 167 virtual rows, scroll,
runtime updates, sorting and twelve reopen cycles per theme. Sorting and
runtime updates retain identity; leaving the page deliberately clears selection
and closes editors. The initial added test wrongly expected selection across
page hiding (2 failed, 56 passed); that expectation was corrected to the existing
contract, and all 58 relevant tests passed. `rc8fixsrc1009m` then passed the
complete source GUI + frozen RC8 packaged Host lane: 180 seconds, 17 cycles,
280 actions, actual UIA selection of the recorded Tracker identity, three-engine
growth, 3 -> 4 -> 3, same-GID HTTP recovery, same-database reopening and all
53 BT/HTTP/video output hashes. Both GUI processes and the fixture exited
normally with zero Job residue. Window p95 was 16 ms, p99 47 ms and maximum
78 ms, with no timeout or hung observation.

Each source process observation was preserved before relaunch. The first raw
trace contains 1827 timer samples, 19 task-settings opens and equal 6487 posted
and applied queue events; sampled pending peak is zero. Startup timer lateness
was 947 ms; subsequent maximum was 103 ms. BT apply maximum was 62 ms,
queue-event apply and database upsert 16 ms, and Tracker apply 32 ms. Tracker
resets were zero and task-model reset calls were four at initialization.
The final increment's full pytest passed 1150 tests with one explicit public
HTTPS skip in 838.31 seconds (`rc8-final-full1009e.log`). Long packaged gates
remain pending; subsequent exact receipts are reported separately. The PowerShell gate passed
20 checks through an independently reviewed native PS5 child wrapper; two
earlier tool-shell attempts failed before starting the tests because PS7 loaded
PS5 modules. Those execution-environment failures are retained separately.
