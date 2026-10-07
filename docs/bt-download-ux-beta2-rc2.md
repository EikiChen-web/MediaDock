# MediaDock v0.3.0-beta2 RC2 UI/UX

Development baseline: `ff98098673ac10b0c375336942d0e7be466a4f57`.
The RC1 candidate remains protected. IPC remains protocol 3.

Global defaults have one editor in Settings: General, Downloads and queue,
Network, BT / Magnet, Video, Components and diagnostics. Other pages navigate
through `AppBackend.openSettings(section)`. Queue edits are a draft until Save;
BT profile Apply retains the existing pause/checkpoint/host-switch contract.
Tracker source management and update preferences use explicit Save in Settings.
Ordinary-file import uses per-task connection and route choices; it does not
persist global defaults. Default file connections live in Downloads and queue.

Task cards use a primary action, Open folder, Task settings, Details, and More.
More retains retry/redownload/cancel and confirmed removal. Pending-task Start
admits that task through existing queue gates without starting unrelated pending
tasks. Paused Resume retains the existing scheduling contract. Task settings bind
Task ID and a session generation; rejected stale operations cannot affect another
task. Global profile adoption additionally binds the confirmed profile generation.
Creation profile stays separate from the adopted current task profile.

BT task settings include Files, Speed, Tracker, and BT. File selection can change
before the first attempt. The reserved output directory is read-only under the
existing exclusive-directory contract. Speed changes require stopped native
activity and apply at the next start/resume, without extending IPC capabilities.

Tracker rows select stable IDs independently of copyable text and show a selected
background and border. Editing fetches the complete URL only for a matching task
session/revision. Failed edits retain the dialog and show local feedback. Successful persistence
is reported separately from native ACK. Sorting and matching revisions preserve
identity; deletion/removal clears invalid selection. Native status from an older
revision cannot decorate the newly acknowledged effective list.

Private Trackers remain read-only. Unknown Magnet supplementation retains both
public and disclosure confirmations. Saved-source application is per task, with
explicit consent, and only confirmed public tasks are eligible. Details are
read-only; the existing diagnostic-copy allowlist stays intact.

The isolated demo writes raw paths, torrent URLs, Magnets and fixture URLs to
`.cache/btux/demo<id>/HUMAN-SANITY.txt`. The human launcher checks the complete
candidate inventory before launch and before reopening its GUI. No fixture UI or
test data is imported by the production application.
The generated REOPEN-GUI.cmd reuses the live demo ID and database; STOP-DEMO.cmd
stops the owned fixture after normal GUI closure.

Automated validation is distinct from human acceptance. The final readiness
marker authorizes the eight-item human checklist only. No tag, archive, push,
or release is part of RC2 closeout.

Automated source validation on 2026-10-07:

- Focused: 131 passed; BT targeted: 216 passed; three-engine targeted: 191 passed.
- Full pytest: 910 passed, 1 expected skip (explicit public HTTPS gate).
- PowerShell development shell: 20 passed; Python and PowerShell syntax checks passed.
- Real source/offscreen fixture gate: PASS, including Tracker ACK, waiting-peer
  rotation, three-engine payload overlap, pause/resume and restart persistence.
- Visible Windows Qt: 112 screenshots, Light/Dark, measured 125%/150%,
  1366x768/1920x1080, long URL/file names and mixed Chinese/English; no QML warnings.
- Independent read-only review findings closed; diff whitespace check passed.

Receipts are isolated under `.cache/btux/rc2tests`, `rc2src1007b`,
`rc2visual1251007d` and `rc2visual1501007d`. The full-suite skip and loopback fixture
results do not qualify public-network field behavior. Human acceptance remains
`NOT_EXECUTED` until the eight-item checklist is completed by a human.
