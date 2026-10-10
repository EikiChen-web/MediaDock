# RC9 E: same-task BT file maintenance

Implementation: file manager opens an independent resizable window with a
virtualized native-index tree, tri-state folders, fixed footer, 0/4/7 draft
priorities, transferred/local progress and verified-piece progress. Hidden
views stop receiving projections; identical samples emit no model changes.
Changed rows are coalesced without model reset. Priority is not a sequential
episode-download guarantee; unselected files never show completed status.

Apply/recheck persists a matching operation nonce and revision before pausing
the original writer. Stop uncertainty retains its slot and waits. Only after
stop ACK does the same task reserve the ordinary BT/checking quota. Native
maintenance uses upload mode, stop_when_ready, no Tracker/peer/DHT/PEX/LSD
sources and no Web seeds. Fresh checking plus matching native file-priority
ACK precedes stop/save/remove. Commit of the new selection follows positive
stop confirmation and DB persistence; task remains paused until explicit
resume. Cancel/deselect does not delete content or create another Task ID.

Persistence failure retains the old priorities, operation and slot. Retry saves
the receipt without creating another writer. Closed/switched windows do not
receive another task's revision. Maintenance interruption never grants normal
exit download-recovery consent. On restart it is held for explicit retry/cancel.
Deletion during maintenance is blocked with a visible explanation; complete or
cancel the operation first, then use the existing confirmation path.

The first actual source Host test found a supplement/resume defect: resume
carried 94 piece priorities (only two enabled), overriding a newly ACKed file
priority vector. Native get_file_priorities alone was insufficient evidence.
Host now discards advisory resume piece priorities before applying the task's
authoritative file priorities. Partial blocks, content, metainfo and paths are
preserved. This behavior is documented by the native
[file/piece priority API](https://libtorrent.org/reference-Torrent_Handle.html).

Actual native/source evidence: `D:/Codex/MediaDock/.cache/bt2a/efiles1010b/`
`result.json`, exit 0, v1/v2/hybrid each 47 long Chinese/Japanese files. Same
task supplement ACK, zero maintenance payload through final stop ACK, Host
reopen, explicit supplement transfer, corrupted owned file detected by recheck,
explicit repair/output SHA256 PASS, raw torrent/hash identity unchanged. All
six Host exits normal/0 and three fixture exits 0. Immediate add→stop proves
zero-payload maintenance stop, not interruption of a long-running disk check.

Extended actual Host run `efiles1010c/result.json` also passed, exit 0: all
47 files for each identity were downloaded and SHA256-checked, then an already
complete torrent accepted a changed priority vector with native ACK and a
fresh verification pass. All maintenance traffic stayed zero through final
stop confirmation; six Host and three fixture exits were normal/0. This is a
source Host result, not a packaged GUI result. Targeted source regression:
146 passed in 12.62 s (`etarget1010g.xml`).

Independent review A found four P2 boundary defects despite those passes:
task Cancel could revive pending maintenance; maintenance Tracker commands and
final-stop traffic were insufficiently guarded; post-commit scheduling failure
could strand a receipt; the BT list action area could overflow. Original
BLOCKED review is retained. Fixes invalidate cancelled operations, reject
maintenance Tracker/announce in Host and adapter, require final stop zero
payload, separate committed results from later scheduling, and fit/check all
BT actions within both list/card rows.

Independent review B additionally required unconfirmed maintenance stop to
retain its attempt and permit, even when the receipt includes an error.
False/missing/error-with-False receipts now follow stop_uncertain convergence;
only positive ACK (or confirmed owner closure) permits final stopped. Three
negative controls prove no second writer and explicit confirmation retry.
Review C passed these affected paths; 31 targeted passed (`etarget1010l.xml`),
alongside 174 regression/layout passes (`etarget1010i.xml`). Original review
B BLOCKED and etarget1010k (fixture used a pre-operation BT snapshot) remain
preserved. The corrected fixture reads the persisted operation; no safety
assertion was weakened. Collection failure etarget1010h is also retained.

Original `efiles1010a` timeout/bounded shutdown is retained as FAIL. Source
test collection failure `etarget1010b` (wrong filename), `etarget1010e`
(test omitted an explicit OnlyQueue hold for a second task), and `etarget1010f`
(fault injection leaked into fixture teardown) are retained and independently
distinguished from the product lifecycle defect. Assertions were not weakened.

Full packaged GUI file-management and overlap qualification remains pending
the final RC9 candidate. Public-network validation remains PARTIAL.
