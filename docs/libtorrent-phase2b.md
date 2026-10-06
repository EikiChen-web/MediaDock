# Phase 2B — BT network profiles and bundled host

Phase 2A accepted baseline: `3c5ea65fd7a50802fafb889debcdab7f5612fb3c`
(`Add libtorrent BT and magnet prototype`). The 717-pass / one expected-skip
source gate and human GUI R2 acceptance preceded that commit. Historical failed
gates and older release assets remain unchanged.

## Supported policy

| Capability | Loopback demo | Direct | SOCKS5 without authentication |
| --- | --- | --- | --- |
| Explicit public consent | No public access | Required | Required |
| IPv4 TCP peers | 127.0.0.1 only | Yes | Proxied outbound only |
| HTTP / HTTPS trackers | 127.0.0.1 only | Yes | Proxied; domain ATYP |
| DHT | Off | Explicit opt-in; fixed bootstrap | Off |
| PEX | Off | Explicit opt-in | Off |
| UDP trackers | Off | Explicit opt-in | Off |
| uTP / IPv6 | Off | Off | Off |
| LSD / UPnP / NAT-PMP / web seeds | Off | Off | Off |
| Inbound listener | IPv4 loopback | IPv4; configured and bound ports shown | Off |

SOCKS endpoint accepts a literal IPv4 address and port. Authentication, hostname
proxy endpoints and userinfo are rejected. BT does not inherit HTTP settings or
environment proxies. `force_proxy` is not used. HTTPS certificate verification
and native SSRF mitigation remain enabled. An unsupported UDP-only resource
fails explicitly unless it has another supported discovery source.

The settings are supplied when constructing the native session. No default
public session is created first. The production DHT bootstrap list contains only
`dht.libtorrent.org:25401`. User metadata tracker tiers are retained, with native
retry and backoff. Binding locally does not establish public inbound reachability.

## Profile and lifecycle contract

There is one active profile per data root. A task and its metadata preview bind
to a profile ID and generation. A mismatched task fails without reserving a
Queue slot or spawning a host. Changing the default does not silently migrate
existing tasks. Explicit adoption keeps attempt history, clears manual peer
cache and creates no transfer until the user resumes it.

Switching cancels previews, pauses/checkpoints active BT, waits for owner-thread
state convergence and confirmed old-host exit, then saves a new generation.
Terminal rows remain unchanged. HTTP and video tasks continue. Resume state is
namespaced by profile ID/generation; old connections and discovery state cannot
be reused. Restart restores tasks paused, including sharing tasks.

TaskQueue remains the only scheduler. Pause releases a slot only after native
acknowledgement and checkpoint/removal convergence. A task-local tracker or disk
failure does not close the shared host. Stop receipts include native traffic
counters frozen after the pause acknowledgement. Counters describe native
torrent traffic, not a claim about every OS or link-layer byte.

## Private content and privacy

Original info dictionaries, private bits and info-hashes remain unchanged.
Private tasks disable per-torrent DHT, PEX and LSD, discard manual/resume peers,
and use their original authorized trackers. Unknown magnets are not assumed
public or private from the hash; the UI explains that a private source may need
its original torrent file.

This version rejects top-level torrent `nodes` before constructing native
`torrent_info`. In the locked native library these nodes can trigger local DNS
independently of session DHT/proxy flags. It does not strip or rewrite the user's
torrent as a workaround. Web seeds and unsafe peer address ranges are disabled.

Copied diagnostics expose safe phase, error code, profile identity, component
versions and counts. They omit tracker passkeys, sensitive magnet strings,
peer-address lists, proxy credentials and personal paths. Raw controlled fixture
receipts remain in ignored test evidence, outside production diagnostics.

## Managed sidecar

`tools/bt_host/` is a complete independently built component: host EXE, locked
libtorrent extension, CPython/DLL runtime, full notices and an exact file/size/
SHA256 inventory. IPC protocol is 2; host version is `0.2.0-p2b`; libtorrent is
2.1.1 / runtime 2.1.1.0; CPython is 3.12.14 x64 cp312. The GUI never imports
libtorrent and resolves the sidecar from the real application release root.
Missing or incompatible components disable BT without disabling HTTP/video.

Production ignores developer host/Python overrides. Runtime lookup does not
fall back to system Python. Component verification runs outside the UI thread
and repeats before launch. The Windows venv-launcher exception used for source
tests is restricted to an explicitly supplied source root and a process in the
owner's Job; bundled PID verification remains exact.

There is no BT online updater. Tool settings show component availability and
identify online updates as unsupported. Existing media tools and their hashes
are unchanged. The staging exception is restricted to this verified component.
`docs/libtorrent-host-files.json` records the historical Phase 2A runtime lock;
its old EXE is not reused for Phase 2B.

The dedicated clean-commit builder is `scripts/build_bt_candidate.py`. It hashes
the tracked input snapshot, compiles both host and GUI from that frozen snapshot,
checks the locked native dependencies and all staged tools, and writes a new
`MediaDock-BT-P2B-RC1-<id>` directory plus ignored build evidence. It refuses a
dirty tree or existing output. `--check` validates prerequisites without building.

## Evidence and limitations

Local native evidence under `.cache/bt2b/`:

- `networkqual3`: actual proxied metadata and complete file SHA256, domain ATYP,
  HTTP/UDP direct controls, poisoned environment proxies, refusal, timeout,
  unreachable proxy and active-transfer drop. Receiver addresses distinguish
  direct access from forwarding. The native library opens a SOCKS UDP ASSOCIATE
  control connection even with UDP disabled; the non-forwarding UDP sink records
  zero datagrams. That control connection is not advertised as UDP support.
- `discoverydht2`: tracker/x.pe-free metadata via two isolated KRPC nodes, payload
  zero before selection, full public hash; mixed private transfer with original
  info-hash and full file hash, authorized tracker, no private hash in either DHT
  receiver, and zero private DHT/PEX peer-source flags. The fixture-only wrapper
  permits local DHT routing; those changes are absent from production settings.
- `discoverypex1`: a second seeder learned through PEX, independently observed
  inbound connection and actual uploaded bytes, with complete destination hash.
- `profileswitch1`: more than 60 seconds of actual payload growth, responsive
  owner-thread ticks, partial-file selection and hash, confirmed proxy connection
  closure, old-profile refusal, explicit adoption, direct transfer, concurrent
  real aria2/video completion, and restart paused without a host.
- `boundaries1`: forbidden-only tracker plus a safely refused native unfiltered
  control, valid peer positive control, six real native torrent-nodes rejections,
  occupied listen port with no fallback, and direct/SOCKS rejection of a generated
  untrusted HTTPS certificate. The local successful HTTPS control trusts that
  certificate only in its Python SSLContext; no system trust is installed.

Additional native lifecycle/fault receipts are under `.cache/bt2a/p2blifecycle1`
and `.cache/bt2a/p2bfaults1`: v1/v2/hybrid identities, alias duplicates, damaged
piece repair, damaged resume recovery, forced host exit, real leecher sharing,
lost IPC reply convergence, tracker/disk isolation and unsafe path rejection.

Earlier failed qualification attempts remain available: `unitnet1` had a fixture
parent prerequisite error; `target1` exposed an undefined QML adoption condition;
`target5` exposed an incomplete native-alert mock; `networkqual1/2` corrected the
UDP-association assertion and distinguished outgoing peer events from inbound
accepts; `discoverydht1` led to an isolated local-listener/routing diagnostic.
These failed results are not presented as PASS.

Public testing uses the official Ubuntu release source at
https://releases.ubuntu.com/24.04/ and the official tracker. The bounded runner
uses a process-tree deadline, conservative traffic cutoffs and independent
piece SHA1 comparison against the official torrent. Partial piece verification
is not complete ISO hash verification. Public failures may remain
`PENDING_PUBLIC_NETWORK_GATE` while independent local gates continue.

Observation is limited to application/native counters, library alerts, controlled
receivers and proxy receipts. No packet-capture driver or system network changes
are used. This does not promise anonymity, OS-wide absence of traffic, or bypass
of a pre-existing VPN/TUN. IPv6, uTP and SOCKS UDP remain unverified and disabled.

Full source gate, public and packaged candidate receipts are recorded separately;
source and native fixtures do not substitute for actual packaged GUI acceptance.

## Final source qualification

`.cache/bt2b/full2/full.xml`: **770 passed, one expected skip** (503.04 seconds).
The unchanged skip is the opt-in live aria2 HTTPS test. Relative to Phase 2A,
53 cases were added: network profiles 29, component integrity 9, IPC/PID checks
11, torrent-nodes rejection 2 and final stop-traffic ordering 2. No safety
assertion was deleted. This run includes aria2 HTTP/recovery/proxy/no-overwrite
(50), aria2 hardening (21), aria2 UI (5), TaskQueue (25), updater and video,
Playlist/records/details regressions, and BT Light/Dark QML.

The prior `.cache/bt2b/full1` result remains **767 passed, one failed, one skip**.
It exposed a real narrow-window layout regression: placing the BT summary above
the tool list reduced its viewport. The summary now scrolls inside that list;
the original assertion remains. `layoutfix1` has 14 passing layout/BT/ComboBox
cases. `stopmetrics1` has 40 passing native-safety/IPC/metadata cases. Both deltas
received independent read-only review before the final full gate.

PowerShell development-shell checks: **20 passed**. Source offscreen and real
Windows visible-window startup/normal exit passed (`smoke1`). The public runner
and clean-commit compiler runner passed independent pre-execution review.
`jobcontrol1` demonstrates that Job accounting can initially report one process
after its exit handle signals, then naturally converge to zero without a kill.
The runner waits for that convergence and fails if active processes remain.
Original `publicdirect1` receipts retain the premature supervisor failure;
the network portion reached DHT bootstrap/nodes but not metadata within its bound.

`publicsocks1` completed with `PENDING_PUBLIC_NETWORK_GATE`: native HTTPS tracker
reply succeeded through a domain-ATYP SOCKS CONNECT with certificate validation
enabled; metadata/payload did not complete before the deadline. The proxy UDP
sink remained empty and the Job naturally reached zero active processes. This
proves the public HTTPS tracker path, not a public file download. The official
torrent SHA256 is `77a5c11d0255e53a639db920d4805400330a82a70e60e3ad4cda7784a274f329`,
info-hash `62a4d9e139f3315f8716bcccca0cc984a9809da1`.

The actual-runtime compiler GO wrapper was qualified with Nuitka `--version`
before compilation (`compilercheck2.log`). The prior check exposed the need for
`runpy`'s `alter_sys=True`; `compilercheck1.log` preserves that failure.
