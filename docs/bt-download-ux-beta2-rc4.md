# MediaDock v0.3.0-beta2 RC4 real-task handoff

Development baseline: `f994cdb9244fb3252f0578b03c7e7a8eecf61f1e`.
Version remains `0.3.0-beta2`, IPC remains 3. RC1/RC2/RC3, sealed
packages and historical evidence are preserved. The three workspace/queue
architecture and existing task-level native revision ACK remain in place.

The header has one explicitly named HTTP proxy status. It opens the existing
Network Settings page. The BT workspace shows the actual BT profile separately.
HTTP proxy health does not establish the route used by a BT task.

A valid local torrent selection submits the existing metadata-only preview.
Complete URL/Magnet input uses a 650 ms debounce or explicit submission. URL
input shares the bounded batch importer. Cancellation, input changes and profile
changes invalidate the old request; navigation keeps the persistent workspace
and does not submit it again. Reading never creates a queued download or starts
content transfer. The file tree, destination and explicit Queue/Start action
remain the creation boundary. Retry is available after an error or cancellation.

Settings > BT / Magnet > Global Tracker has separate manual-list and URL-list
switches, both off by default. Fetch/Refresh updates the preview and existing
source cache. Save Settings commits the switches and configuration; Cancel does
not enable them. Opening Settings or filling the editable example does not fetch
it. A good cache is preferred; automatic refresh is throttled for 24 hours after
success or an attempted refresh. Invalid, HTML, oversized, timeout and failed
responses retain the previous good cache. Without one, creation keeps the
original torrent flow and reports that the URL source was not appended.

At new public-task creation, original trackers retain their tiers and exact
path/query/passkey. Explicit task additions, enabled manual entries and the
enabled source's latest valid cache are deduplicated and appended. The task
records configuration version and cache provenance. Global refresh, disabling
switches and restart do not rewrite old tasks. Existing task edits still use
their native ACK/persistence path. Saving unrelated global settings does not
start previously pending tasks.

Private torrents receive no global public additions. Unknown Magnet preview
uses its original sources and the confirmed import profile. Public additions
before metadata still need the existing per-task public-resource declaration
and identity-disclosure consent. SOCKS TCP-only filters UDP and retains no
DHT/uTP/direct fallback. Loopback filters all external public entries. No new
protocol, environment-proxy fallback or system network change is introduced.

`make_rc4_real_task_entry.py` creates an ordinary-user Windows PowerShell entry
bound to the complete candidate inventory, launcher, binding and entry SHA256.
It starts the actual packaged `MediaDock.exe` with its bundled Host and the
supported `MEDIADOCK_DATA_DIR` environment variable. Product execution requires
no development Python environment, demo coordinator, fixture or seeder. The
delivery data root is new and independent; automatic GUI qualification uses a
different root and never seeds the delivery database. The entry verifies hashes
on each launch, displays the fixed root and prevents a second simultaneous
entry for that root.

## First launch

Double-click the delivered `START-RC4.cmd`. Confirm the displayed data root and
choose the network explicitly in Settings. Import your own authorized
torrent/Magnet, ordinary file or video task. The entry does not enable public
BT, create demo IDs, start historical tasks or delete downloaded files.

## Reopen after closing

Run that same `START-RC4.cmd` again. It reuses the same database, settings and
recovery data. Do not create another demo to test task persistence.

The acceptance state after construction and required gates is
`READY_FOR_BT_UX_BETA2_RC4_REAL_TASK_ACCEPTANCE`. Real user-task acceptance is a
separate next step. Same-root persistence is a bounded result and does not make
all RC3 human acceptance pass. No tag, archive replacement, push or Release is
authorized by this handoff.

`NETWORK_FIELD_VALIDATION=PARTIAL` remains. Owned loopback and source-driver
checks are listed separately from full compiled-GUI checks. A list fetch does
not establish availability of every tracker in that list; silence from a
public tracker alone is not a product-failure verdict. SOCKS UDP, IPv6/uTP and
web seeds remain unsupported. Automatic checks do not start or accept the
user's historical or real tasks.
