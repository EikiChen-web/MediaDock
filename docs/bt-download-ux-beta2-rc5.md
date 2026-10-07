# Beta2 RC5: BEP 5 nodes compatibility

Baseline: `b6ff6a5991598844f0528d08c45bc54bac4a782b`.
Version remains `0.3.0-beta2`, IPC remains `3`, native remains the locked
libtorrent `2.1.1.0` extension (SHA256
`8eed45e1e99cac609f84d04539754daef97ea6963e4f8f38aa41b437f379a293`).

## Cause and verified loading boundary

RC4 rejected every top-level `nodes` field before native metainfo loading.
The preview controller then labelled all unclassified errors `host_failure`.
This rejected standard BEP 5 metainfo without creating a download task.

The pinned [2.1.1 loader](https://github.com/arvidn/libtorrent/blob/v2.1.1/src/load_torrent.cpp)
extracts nodes into `add_torrent_params.dht_nodes`; the legacy
[torrent_info loader](https://github.com/arvidn/libtorrent/blob/v2.1.1/src/torrent_info.cpp)
also retains them in `torrent_info.nodes()`. The
[session add path](https://github.com/arvidn/libtorrent/blob/v2.1.1/src/session_impl.cpp)
imports both lists. Clearing only ATP is therefore insufficient.

An offline probe of the locked Windows wheel found that the buffer writer
`write_torrent_file_buf` throws `UnicodeDecodeError` for the binary fixture.
That failed path is not used in the product and no dependency was upgraded.

## Exact-byte runtime projection

The existing bounded local preflight decoder is shared with the Host. It
records raw top-level byte spans, rejects duplicate keys, truncation and
excessive resources, and omits only the top-level nodes span from the in-memory
native view. It never reserializes the info dictionary, Tracker tiers, URLs,
piece hashes or v2 piece layers. Nested fields named nodes are not removed.

`torrent_info(bytes)` loads the view; the Host verifies that its nodes are empty
and its info section equals the original raw bytes. Original torrent files
are read-only and the metadata cache still uses the complete original blob,
bound by its original SHA256. Resume reloads that cache through the same path.
Every restricted add clears ATP dht_nodes unconditionally and checks ti.nodes
before session admission, including restored and Magnet paths.

Legal nodes are a list of `[host, port]` pairs, limited to 256 entries, 253-byte
UTF-8 host strings, valid IP/IDNA hostname syntax and integer ports 1–65535.
Hints are validated but never resolved or used. Decoder limits remain 2 MiB,
depth 64 and 100,000 tokens. Existing file/path safety restrictions remain.

## Network and errors

Direct DHT requires explicit user enablement and continues using only the
existing controlled bootstrap. Loopback imports no embedded external node;
SOCKS remains TCP-only with DHT/UDP disabled and no direct fallback. Private
torrents retain disable_dht/disable_pex/disable_lsd flags. Web seeds retain
their existing rejection contract; this change does not enable them.

An optional error_code in the existing reply/status envelope distinguishes
invalid_metainfo, unsupported_metainfo and native_host_failure. Unknown remote
codes fall back to native_host_failure. Native exception text is not shown.
Rejected previews can be retried and do not create partial download tasks.

## Validation and delivery scope

Regression coverage includes raw-byte identity, malformed/oversize nodes,
native v1/v2/hybrid piece layers, tracker and trackerless inputs, profile/private
admission flags, original cache bytes, UI error classification and retry,
metadata-only payload protection, checkpoint restore and independent engines.
The actual complete packaged GUI gate uses owned metainfo and loopback HTTP
responses, an isolated automation root, and no content start before explicit
fixture confirmation. Such evidence is distinct from source-driver tests and
from user real-task acceptance. Final results and package identities belong
to the fresh RC5 closeout receipt, not historical RC4 records.

The SHA-bound ordinary-user RC5 entry reuses the existing launcher logic with
an independent fixed MEDIADOCK_DATA_DIR. Reopening the same entry reuses its
database/settings/checkpoints. It does not run demo coordinators or require a
development venv, and does not enable public networking on its own.

RC4 and older packages and evidence are preserved. NETWORK_FIELD_VALIDATION
remains PARTIAL; SOCKS UDP, IPv6/uTP and web seeds have not been added. No
tag/archive/push/Release is authorized. Stop at RC5 real-task acceptance readiness.
