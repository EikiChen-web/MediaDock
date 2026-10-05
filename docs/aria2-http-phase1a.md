# Phase 1A: public HTTP file prototype

Baseline: `0078f7a29ad80905f69fb2686c9545507ee02a7e` / `v0.1.0-beta3`.
Development branch: `feature/aria2-http`. No release package is changed or built.

## Boundary

`AppBackend -> TaskQueue -> DownloadEngineRouter` delegates absent-engine tasks
to the unchanged `DownloadCoordinator` (yt-dlp). Explicit `aria2_http` tasks go
to `Aria2Engine`; unknown engines fail. The shared contract is `start_task`,
`prepare_stop`, `stop_task`, task-scoped `is_running`, `has_active_processes`,
`set_queue`, `close`. The existing updater scheduling gate controls both routes.

SQLite's existing JSON column stores `raw_options.file_transfer`, schema 1.
It holds execution URL, redacted display URL, fixed directory/name/target,
private work path, network snapshot, connections, GID, attempt, session,
validators and final file/hash. No migration or video archive/metadata parsing.
File tasks are excluded from video record identity. The original URL and proxy
snapshot are private local execution data; diagnostics never export them.

## Scheduling and lifecycle

Only Queue-granted tasks have worker threads or aria2 GIDs. Each task gets one
persisted GID before submission; an ambiguous addUri reply is reconciled by that
GID, never a blind repeated add. addUri uses a single URI and starts paused;
UI-owned Queue state is checked again before unpause. aria2's cap is bounded by
Queue's cap. Workers never mutate Queue, DB or models: queued Qt signals include
the Attempt object (Task ID, generation, session). Stale attempts are ignored.
`is_running(id)` remains true through stop confirmation and final verification.

Each data root takes an OS file lock. One on-demand aria2 owns a random loopback
port and per-launch secret; an authenticated handshake verifies 1.37.0. It never
attaches to an existing service. No config, netrc, cookies, inherited proxy,
P2P discovery, torrent or Metalink following. aria2's `--stop-with-process`
monitors the app PID, including death during process creation. On Windows a
kill-on-close Job Object owns the process before transfers are accepted; abnormal
exit tests qualify the combined protections, not either mechanism alone. Normal shutdown closes
Queue's gate first, pauses and shuts down aria2 with a bounded kill fallback.

The fixed 1.37.0 upstream has no configurable HTTP-only redirect limit. A narrow
loopback GET relay validates every upstream request/redirect with Python's
default TLS verification and an explicit direct/HTTP-proxy snapshot. It passes
aria2's Range requests and bytes without segmentation, assembling, file writes,
retry or scheduling. Only aria2 selects segments and writes/control-files.
The relay strips Metalink and redirect headers; it is token-addressed and cannot
act as an arbitrary proxy. Loopback RPC bypasses all download proxies.

## Files and recovery

Windows filename rules and canonical case-insensitive targets reject collisions
with unfinished tasks and existing files. Every task owns
`<destination>/.mediadock-parts/<unique-id>/payload.part` plus aria2's control file.
Final creation uses an atomic **no-overwrite hard link**, then unlinks the work
name. This prototype requires a local filesystem supporting hard links. A late
target collision preserves the work file and fails instead of overwriting.

Paused GIDs are confirmed inactive before releasing Queue slots. On resume their
old relay address is retired and the same GID is registered against the persisted
control file. The DB alone restores user tasks, paused by default. No aria2
session file independently restores them. Restart requires both part and control
file, Range support, and unchanged strong ETag/Last-Modified or a trusted expected
hash. Every relayed response checks available validators. Missing/corrupt control
data, changed resources and non-resumable partials fail while preserving bytes.
An explicit “从头新下载” allocates a new work directory/GID and preserves old parts.
Abnormal recovery can return to the last one-second aria2 checkpoint.

Completion requires an inactive complete GID, existing work file, actual SHA256,
expected hash comparison when supplied, then successful no-overwrite creation.
Without a trusted expected hash, the UI reports transfer completion only.

## Scope and development input

Public HTTP/HTTPS GET, single URL or up to 20 separate tasks, connections 1/4/8
(default 4), direct or configured HTTP proxy. No auth/cookies, arbitrary headers,
FTP/SFTP, BT/magnet, mirrors, automatic execution, or aria2 update provider.
The dedicated dialog does not trigger video analysis. Details never probe files
with ffprobe. Existing video behavior, including watch+list, remains delegated.

`scripts/fetch_aria2.py` acquires the official pinned Windows x64 input into the
ignored `tools/aria2`; `tools/aria2-input.json` records provenance/version/hashes.
Upstream asset digest is null: calculated hashes identify the downloaded bytes,
not an official checksum/signature. The original COPYING, LICENSE.OpenSSL and
bundled README notices remain with the tool. Existing media tool inputs and
sealed Beta1/2/3 packages remain untouched.

References: [aria2 1.37.0 manual](https://aria2.github.io/manual/en/html/aria2c.html),
[official release](https://github.com/aria2/aria2/releases/tag/release-1.37.0).
