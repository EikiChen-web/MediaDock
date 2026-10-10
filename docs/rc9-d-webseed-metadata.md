# RC9 D: Web seed metadata compatibility

Source and native gates: PASS. Full packaged GUI gate: pending final RC9 qualification.

RC8 rejected Web seeds imported by native `torrent_info.web_seeds()` before
its file tree could be shown. The pinned binding did not import every
`httpseeds`-only input. RC9 explicitly validates both bounded raw fields, then
copies original bencoded spans into an in-memory native view without `nodes`,
`url-list`, or `httpseeds`. Original torrent files/cache bytes remain unchanged.
The info dictionary, hashes, piece hashes/layers, tiers and private flag are not
reserialized. BEP 19 permits FTP/other schemes: a structurally valid ignored
source is not rejected merely because its transport is unsupported.

Native loading, add parameters and resume loading all enforce empty discovery
nodes and Web seed sources. `override_web_seeds` remains mandatory. Profile,
TLS, proxy and private contracts remain unchanged. This change enables metadata
compatibility only; Web seed transfer remains unsupported.

Pinned libtorrent 2.1.1.0 evidence: `url_seeds` survives resume serialization;
deprecated `http_seeds` can be assigned in memory but is not serialized. The
tests distinguish these cases and prove the precondition before clearing.
They do not claim that BEP 17 was actually injected through resume.

Validation on 2026-10-10:

- 105 targeted tests passed, `dtarget1010b.xml`, exit 0.
- Offline pinned-native gate: v1/v2/hybrid, public/private, Loopback/Direct/SOCKS,
  identity/tier/piece-layer preservation and runtime/resume isolation passed.
  `.cache/rc9/webseed-native1010b.json`; no session or network requests.
- Original official Debian 13.7.0 netinst torrent (60,948 bytes), SHA256
  `690700ed8de8d0987fcf8c136507471b1588b996696ca34f9cf972ee09b849e0`,
  contains two `url-list` entries. Its one-file tree and unchanged identity
  passed offline native loading. No ISO, peer, Tracker or DHT request was made.
- Actual source Host lifecycle: `D:/Codex/MediaDock/.cache/bt2a/dlife1010a/`
  `result.json`, exit 0: all three identities transferred owned Loopback
  payload, output hashes passed, corrupted content repaired, resume/Host
  restart retained Tracker deletions, and Web seed observer recorded zero
  requests. All normal Host/fixture exits passed; one deliberate Host death
  tested restart. Public-network validation remains PARTIAL.

Original probe failure `webseed-native1010a.log` and earlier review BLOCKED
results are retained. Its wrong assumption that 2.1.1 serializes `http_seeds`
was resolved with an explicit offline API measurement, not hidden by deleting
  the assertion or failure. Independent review is recorded alongside the gate.

Independent read-only code/security review: PASS, no code blockers. Its
nonblocking report correction about the previous BEP17 behavior is applied
above. Complete EXE qualification remains a separate final gate.

Sources: [BEP 19](https://www.bittorrent.org/beps/bep_0019.html),
[BEP 17](https://www.bittorrent.org/beps/bep_0017.html),
[Debian official torrent entry](https://www.debian.org/CD/netinst/index.en.html).
