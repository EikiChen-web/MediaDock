# RC9 C1 normal-exit recovery

Status: C1_GATE_PASS. This status applies only to stage A.
Baseline: main 8b8eb7a3c485190a0fe3fff032237acd5f77942e, with RC8 product
36bbfbca8ab2b5fd4fa1099f0453e5740adb2c2b unchanged.

## Cause

The typed setting is general.restore_incomplete_tasks (default true); its actual
JSON key is the flat `restore_unfinished_tasks`. Settings correctly reads and
writes it. AppBackend passes it as `restore`, but
passes `auto_resume=False` to the three-queue coordinator. Normal exit pauses
the running tasks without preserving whether the pause was initiated by the
user or by exit. On startup, HTTP and BT restore as paused. Video's older
auto_resume path would also admit a manually paused row, so simply changing
the constructor flag is unsafe.

The unchanged source backend negative control reproduced both defects in a
fresh short local test root: normal exit/reopen left all three engine tasks
paused; legacy auto_resume started a user-paused video. Result: two failures,
exit 1. The initial temporary-directory and long-path setup failures are kept
as separate receipts; they are not evidence of the product defect.

## Required bounded fix

Persist a task-bound normal-exit interruption intent before requesting stop.
Confirm it only after writer stop/resume and owner cleanup are positively
complete. A retry of exit retains the same token; uncertain stop cannot confirm
it or release the writer permit. Terminal states, explicit pause/cancel and
explicit restart supersede the exit intent.

Read historical tasks independently of whether automatic scheduling is enabled.
Only a confirmed normal-exit intent can request startup admission. User-paused,
never-started, concurrency-pending, failed and legacy ambiguous rows do not gain
new consent. The existing BT profile comparison and all Queue limits remain
the admission authority. Saved bytes/progress survive; stale speed and ETA do
not become live measurements.

## Evidence lanes

- Source Qt backend with fake engine owners: baseline defects reproduced.
- Targeted regression: 205 passed (272.08 s, exit 0), source Qt backend and
  fake-owner safety controls plus existing HTTP/BT/Queue/startup tests. Receipts
  are in the worktree .cache/rc9/c1fix100e.xml and c1fix100e.log. Further
  superseding-user-action and checkpoint-failure controls: 19 passed (2.17 s).
- First full run: FAIL, 1172 passed / 4 failed / 1 public-lane skip, 842.19 s.
  The extra unconditional uiReady pump started fresh pending rows before explicit
  Start and caused the four original GUI assertions to fail. It was removed.
- First independent review: BLOCKED (five P2 findings), preserved unchanged.
  Four directed source controls reproduced four failures (1.18 s). After fixes,
  180 targeted tests passed (37.60 s), including those original four controls,
  original full-run GUI assertions, and RC8 lifecycle/Tracker/stability regressions.
- Focused independent re-review: PASS; all five P2 findings closed, including
  owner-batch identity, database confirmation and the bounded payload fixture.
- Full source re-run: PASS, 1181 passed / 1 explicit public-HTTPS lane skip,
  830.79 s, exit 0 (.cache/rc9/c1full1010b.xml and .log).
- Source GUI with packaged Host: PASS, c1source1010c. Visible Settings saved
  false/true/false; two same-database reopens preserved consent and setting.
  Three actual engines resumed without Start/Resume after normal exit; 47 BT
  outputs plus HTTP/video matched SHA256. Manual-paused and never-started
  controls remained inactive. WM_NULL p99 32 ms, max 125 ms, zero hung/timeout
  samples. All three normal GUI exits and natural Job zero-residual checks passed.
  Earlier source A/B FAIL receipts remain intact: flat-key observer mismatch and
  exclusive screenshot filename collision, respectively. The final observer
  flow has separate synthetic qualification and independent review.
- Complete packaged MediaDock.exe, three-engine payload/normal exit/same DB
  reopen/final hashes: PASS in c1pack1010a, exit 0. The Dark full EXE lane
  separately saved false/true/false through GUI controls, recovered all three
  engines without Start/Resume, kept manual/never-started controls inactive,
  verified every output hash and retained the disabled setting on third launch.
  WM_NULL p99 31 ms, max 78 ms; zero hung/timeout samples. All three GUI exits
  were 0 and Jobs drained naturally to zero, without termination.
- Stage A independent review: PASS. Product commit:
  973627be7e2d02eaab91e38ddc97bce6ca2d0305. Two subsequent observer-only commits
  leave all product source bytes unchanged.

Stages B through F may now begin; their implementation and acceptance remain
separate. No complete RC9 readiness claim is made by this root-cause report.

The fixed implementation stores a schema-1 normal-exit marker in each existing
task's options; it does not change the database schema or IPC. Marker confirmation
is one database transaction after stopped writers and asynchronous owner cleanup.
Startup loads history even with auto recovery disabled, consumes eligible markers
once, holds ambiguous pending rows, and admits recovered rows after UI readiness.
The checkbox now describes this narrower normal-exit contract explicitly.

Automatic pending transitions retain startup admission holds; explicit
Start/Resume/Retry clear them. HTTP internal late-stop cleanup is distinguished
from user pause. New stop-ACK persistence completes before releasing a Queue
slot; failed persistence retains it for safe-stop retry. Database confirmation
validates the exact expected stopped-task set in one transaction. Each cleanup
thread records its own finished/error result, so an old failed cleanup cannot
confirm a replacement batch. A live checkpoint is reused only for the same
owner-thread tuple; all checkpoint threads must finish before exitReady.

The existing owned-window stress harness has an explicit C1 lane. It uses the
packaged Host to prepare only self-owned Loopback metadata, then visible GUI
controls to save the setting, start tasks and manually pause a control task.
After normal exit, no Start/Resume controls are invoked on the second launch.
Three real engines must grow payload and finish with 47 BT file hashes plus
HTTP/video hashes; manual and never-started controls remain inactive.
Source GUI with packaged Host and complete packaged MediaDock.exe are separate
receipt lanes. Qt disk cache is redirected to each new QA root, using the
[documented QML_DISK_CACHE_PATH setting](https://doc.qt.io/qt-6.10/qmldiskcache.html).
