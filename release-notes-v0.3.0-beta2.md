# MediaDock v0.3.0-beta2 candidate

This candidate adds per-task Tracker management, bounded torrent and Tracker
list URL imports, and independently configured BT/file/video task quotas.
Historical releases remain sealed; this candidate is awaiting fresh human sanity.

Tracker changes preserve original metainfo, task identity, tiers and file
selection. Configuration is saved before the managed native host confirms its
revision. Paused tasks apply changes when resumed. Private torrents retain their
original authorized Tracker list. Unknown Magnet supplementation requires an
explicit public declaration and disclosure confirmation; it never uses public
templates automatically before metadata is known.

Imports support local torrents, HTTP/HTTPS torrent URLs including explicit
suffixless imports, Magnet links and up to twenty plain-text inputs. URL reads
use the selected Direct or SOCKS5 TCP profile with validated TLS, bounded sizes,
redirects, cancellation and total deadlines. Tracker source caches preserve the
last valid result. Automatic daily refresh and new-public-task templates are
separate default-off options; no third-party sources are preinstalled.

Existing installations keep their saved shared quota until explicitly choosing
independent quotas. New installations default to BT 4, ordinary files 2, video 1;
each is 1..8 and their total is at most 16. Checking occupies one BT permit and a
BT task slot. Decreasing quotas drains active work without killing it. Peerless
BT rotation requires 120 seconds of continuous current-attempt/profile evidence
with no upload/download payload and an eligible successor. Stop confirmation and
checkpoint precede releasing the slot; explicit user pause is never auto-resumed.

The native library and bundled aria2/yt-dlp/FFmpeg/ffprobe/Deno versions are
unchanged. SOCKS remains unauthenticated IPv4/TCP with proxy-side destination DNS;
SOCKS UDP, IPv6, uTP, web seeds, browser integration and automatic sharing policies
are outside this release. FIELD_VALIDATION remains PARTIAL. Prior inconclusive
public Magnet/SOCKS validation remains PENDING, not a new public-network PASS.
