# BT download UX Beta2 design

Baseline: `v0.3.0-beta1`, commit `ece3ab0b0a57d09c66d084e109a761f3c6384e66`.
Historical candidates, archives, notes and checksums are immutable. All new
runtime evidence uses a separate ignored `.cache/btux` root.

## Tracker authority

`raw_options.bt` keeps immutable original tracker rows and a separate versioned
configuration (stable UUID, URL, tier, source). Host IPC protocol 3 explicitly
requires tracker capability; marketing versions do not establish compatibility.
Configuration is persisted on the Queue owner thread before asynchronous host
application. Native `replace_trackers` applies only to the current handle; a
receipt must match task, attempt, host generation and configuration revision.
Resume trackers are discarded before the current configuration is applied.
Unknown fields remain unknown. Manual announce respects native minimum intervals
and is throttled separately from tracker success. Private torrents are read-only.

## Import authority

Network imports use the selected BT profile snapshot, validated TLS, bounded
redirects, body sizes and total time. Direct uses checked public IPv4 destinations;
SOCKS5 uses proxy-side domain resolution, without environment proxy inheritance or
direct fallback. Controlled loopback fixtures are confined to loopback mode.
Remote bytes become a temporary metainfo input, validated by the managed host;
only confirmed file selection creates a Task. Preview cancellation/profile
generation rejects late delivery. Batch imports have per-entry identities and
states, at most 20 inputs, two fetches and one native metadata preview.

Tracker source caches have at most ten sources, bounded list parsing and atomic
settings persistence. Cache refresh never implicitly changes existing tasks.
Auto refresh and new-public-task templates are separate, default-off settings.

## Queue authority

TaskQueue remains the only scheduler. Shared mode preserves old user limits;
new installs use independent BT/file/video limits 4/2/1. Unique running IDs count
starting, active and unconfirmed stopping attempts. Limits are 1..8, sum <=16.
BT disk checking occupies one additional checking permit and its normal BT slot.
Reducing a limit drains naturally; raising it pumps eligible work. Profile and
updater gates retain precedence. Toolbar and settings share one persisted policy.

Peer-wait rotation uses monotonic, current-attempt/profile payload observations.
Only continuous peerless/no-payload evidence with an eligible BT successor can
request scheduler pause. The original slot remains held until checkpoint and
stop acknowledgement. User pause overrides scheduler intent. Yielded work moves
behind eligible successors with cooldown; healthy uploads/checking are excluded.

## Verification and delivery

Fresh unit/regression gates and independent blocker review precede exact commit.
New GUI and host are built from that clean source into a unique Beta2 RC1.
Controlled Season fixtures plus HTTP and real yt-dlp transfers must prove payload
overlap, hashes, checkpoint/rotation and normal process cleanup in source and
package. A hash-bound isolated launcher is validated before human handoff.
Public FIELD_VALIDATION stays PARTIAL; prior public PENDING evidence stays PENDING.
No tag, archive, push or remote release is authorized.
