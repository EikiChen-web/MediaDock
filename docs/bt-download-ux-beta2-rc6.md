# Beta2 RC6: original Tracker compatibility

Baseline: `b0eb84425e4645a3c7c13896523a9817fafbf4a8`. Version stays
`0.3.0-beta2`, IPC stays `3`, and native libtorrent stays locked at `2.1.1.0`.

## Read-only original-file diagnosis

The authorized original file is 220575 bytes, SHA256
`cbb91dcaa284dc9de538a4feea6516a46e8a6c752a72db178be271bc268e6f22`.
It is public v1 metainfo with 47 files (10435296330 bytes), 10 valid nodes,
and infohash `9afb63ff7b49ec4090da0bfb9f1b34af8250994a`.
The offline audit created no Host/session and made no discovery requests.
The existing acceptance settings were read only: Direct, DHT/PEX/UDP enabled,
IPv6/uTP disabled. No settings or original file were changed.

There are 163 announce-list tiers and 164 raw Tracker fields including
announce. In that Direct profile, 149 are supported, 10 are malformed,
and 5 are unsupported: one HTTP IPv6 literal (tier 17), three UDP IPv6
literals (tiers 75–77), and one wss endpoint (tier 137). Endpoint, path,
query, authentication and token text are omitted from the audit report;
individual URL digests bind the classifications. The native loader silently
drops the ten malformed fields, but retains the five unsupported endpoints.
Successful native file-tree parsing then reached strict `initial()` URL
validation, which rejected the entire preview on the first IPv6 Tracker.
This ordinary validation exception was mapped to native_host_failure. That
label is not evidence that the historical Host process exited.

Global Tracker templates do not participate in preview: the engine invokes
prepare_metadata only on enqueue, after metainfo and file selection. Their
rules are unchanged by this repair.

## Original authority and effective native view

The bounded raw parser retains announce-list ordering, exact URL strings,
duplicates and tier numbers, including unavailable URLs. BEP 12 announce-list
takes precedence; the complete original blob preserves announce too. URL
bytes outside UTF-8 remain reversibly retained but cannot be admitted to
native. Structural and resource limits remain enforced.

Only the effective native view normalizes supported scheme/authority, safely
deduplicates URLs, and filters invalid, unsupported and profile-disallowed
entries. Signed path/query/percent encoding remains exact. Original bytes,
info dictionary, hashes, piece hashes, layers and file paths are unchanged;
the existing RC5 in-memory nodes isolation remains in force.

The existing [2.1.1 override_trackers contract](https://github.com/arvidn/libtorrent/blob/v2.1.1/include/libtorrent/torrent_flags.hpp)
overrides torrent_info Trackers with the ATP view, including an empty view.
Revision ACK, identity checks, deletion and restoration continue to use the
persisted task configuration rather than reapplying globals or resume Trackers.

An unavailable Tracker does not prevent reading otherwise valid files.
Preview shows unavailable counts and warns when no usable discovery source
exists. Private metainfo can be inspected without a usable authorized Tracker,
but remains authorized-only with DHT/PEX/LSD disabled and no public fallback.
Direct UDP/DHT still require explicit enablement. SOCKS is TCP-only without
UDP/DHT or direct fallback; Loopback excludes external Trackers. Unknown
Magnet discovery retains its source policy and per-task disclosure consent.
TLS validation, SSRF mitigation, paths, nodes and web seed boundaries remain.

The existing IPC envelope carries allowlisted invalid_tracker,
unsupported_tracker and profile_tracker_unavailable codes, alongside the
metainfo and native_host_failure codes. Native exception text is never shown.
Validation failures keep the Host request loop retryable and create no tasks.

## Validation and handoff scope

Final gate results and package hashes belong to the new RC6 closeout receipt.
Source GUI with packaged Host and complete packaged MediaDock.exe are separate
lanes. The original-file packaged GUI preview uses a fresh isolated Loopback
root, creates no original download task, and is repeated after reopening the
same database. Discovery against original public endpoints is not executed.
Owned fixtures cover lifecycle and HTTP/video/BT workspace concurrency.

The SHA-bound RC6 ordinary-user entry uses a distinct fixed MEDIADOCK_DATA_DIR,
actual packaged GUI/Host, and no demo or development venv. Reopening the same
entry reuses its database, settings and recovery data. Network choice remains
explicit in Settings. Historical RC5 and earlier assets/evidence remain intact.
NETWORK_FIELD_VALIDATION remains PARTIAL; SOCKS UDP, IPv6/uTP and web seeds
remain unsupported. No tag/archive/push/Release; stop for real-task retest.
