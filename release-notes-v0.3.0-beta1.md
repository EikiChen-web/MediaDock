# MediaDock v0.3.0-beta1

This beta adds BT and Magnet downloads through an isolated, bundled libtorrent
host. It includes file selection, partial downloads, pause/restart/resume,
selected-content completion and explicit manual sharing. Sharing can be started
only after the selected content is complete; selected completion is not a claim
that the entire torrent is a full seed. BT may upload while downloading.

The public Direct profile supports IPv4 TCP peers, HTTP/HTTPS trackers and
explicitly enabled DHT, PEX and UDP trackers. The bundled BtEngineHost contains
its native runtime and notices; no system Python installation is required.
This candidate also fixes a task-card badge that could remain at “校验中” after
the native phase had changed to waiting_peers. It now displays “等待节点”.

## Validation and field status

Retained validation includes real public Direct payload, independent complete
piece hashes, packaged selected transfer/hash, actual local leecher sharing,
pause/restart/resume and isolation of BT from HTTP and video engines.
The Direct Debian control used a peer-only copy of official metainfo, preserving
the info-hash, file tree and trackers. It does not establish acceptance of the
original official metainfo containing web seeds, or a full ISO hash.

NETWORK_FIELD_VALIDATION = PARTIAL

PUBLIC_DIRECT_PAYLOAD = PASS

Independent public DHT Magnet discovery remains PENDING; public ut_metadata is
UNPROVEN. Public SOCKS5 tracker discovery and TCP payload remain PENDING; public
SOCKS5 peer transport is UNPROVEN. Controlled integration successes do not mean
all public network gates passed. Historical inconclusive/pending results remain
unchanged. No same-mode stock PASS / packaged FAIL has been established.

## Magnet: BETA / BEST-EFFORT PUBLIC DISCOVERY

Public discovery depends on tracker/DHT and swarm conditions. A file tree may
not be available immediately, and metadata acquisition may time out. Controlled
metadata paths have been verified, with zero media payload before selection;
independent public DHT Magnet discovery field evidence is still pending.
For private resources use the original authorized .torrent: a bare Magnet does
not identify private status before metadata. Private torrents use authorized
trackers and do not publish through DHT/PEX/LSD.

## SOCKS5: EXPERIMENTAL TCP-ONLY

Only peer TCP and HTTP/HTTPS trackers use this mode. The proxy must be a no-auth
literal IPv4 endpoint; tracker hostnames are resolved through the proxy.
DHT, PEX, UDP trackers, uTP, inbound listeners, authentication and IPv6 are not
supported in SOCKS mode. Controlled proxy fault tests observed no Direct
fallback within their documented observation scope.

This feature does not provide anonymity, a full tunnel, or a system-wide IP-leak
prevention guarantee. Public tracker/peer/payload field validation is incomplete.
MediaDock does not silently select Direct when a SOCKS connection fails.

## Compatibility and scope

- This beta rejects torrents containing web seeds or top-level embedded DHT
  nodes. It does not silently rewrite the original torrent.
- UPnP, NAT-PMP and LSD are OFF. IPv6/uTP are not verified and are disabled.
- Metainfo is limited to 2 MiB and 10000 files. Task roots must be managed local
  fixed-drive paths; network drives, symlinks and reparse targets are unsupported.
- Automatic ratio/time seeding, sequential playback and complex live file
  selection changes are out of scope.
- Connected peer counts describe the current connections, not whole-network
  seed counts. Local listening success does not prove public inbound reachability.
- BT component online updating is not provided in this beta.

## Version convention

Release label: v0.3.0-beta1. App/host display version: 0.3.0-beta1.
Python/PEP 440 version: 0.3.0b1. Windows FileVersion/ProductVersion: 0.3.0.0
(the current resource compiler requires numeric values); the bundled manifest
records the release label separately. BT IPC protocol remains 2.

RC1 human sanity was PASS WITH FINDING (the stale badge fixed for RC2).
Manual sharing was NOT EXECUTED in that human session because the selected
Debian content was incomplete; independent packaged real-leecher/sharing evidence
is retained. RC2 requires its own human sanity before any sealing instruction.
