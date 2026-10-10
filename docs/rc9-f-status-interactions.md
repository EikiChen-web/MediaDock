# RC9 F: status and interaction contracts

C3: BT restart/retry retains durable bytes and progress until the production Host reports fresh file verification. Checking clears old download/upload rates and ETA. Verified downloading uses current remaining bytes/rate; completed, stopped and sharing rows do not show a stale ETA. HTTP retry retains its existing independent lifecycle.

New settings default to Direct. Explicit saved Proxy/Direct settings and legacy explicitly saved proxy configuration keep their previous interpretation. A proxy poll warning is shown only for a current HTTP/video Proxy route; BT displays its actual independent profile.

Connected counts come from native `num_peers` and `num_seeds`, not DHT discovered-node counts. Zero connected peers does not prove an unavailable Tracker or an empty swarm. Waiting text directs the user to actual Tracker/BT settings. Binary capacity formatting uses KiB/MiB/GiB/TiB; details retain raw bytes.

The pinned libtorrent 2.1.1 binding converts native tracker clock time into an epoch timestamp (`bindings/python/src/torrent_handle.cpp`, `to_posix_time`). `min_announce` is the minimum allowed announce time, not an elapsed timer. Due values display "现在可以通告"; future values show remaining wait and clock time. UI changes never issue announce RPCs or relax native intervals. The error display keeps a validated category and numeric value; code 2 is not labelled as a guessed timeout. Sources: [pinned binding](https://raw.githubusercontent.com/arvidn/libtorrent/v2.1.1/bindings/python/src/torrent_handle.cpp), [Tracker reference](https://libtorrent.org/reference-Trackers.html).

Cards expose a primary operation, BT file management and a 32-pixel More button. The same stable-task menu is reached by button, right click, Menu key and Shift+F10. Delete requires confirmation and the queue's existing stop/maintenance guards. Deleting a queue record does not delete downloaded files here. Late menu actions cannot apply to a reused/deleted task identity.

Opt-in numeric GUI observations require both `MEDIADOCK_UI_METRICS=1` and an explicit `MEDIADOCK_DATA_DIR`. Bounded samples contain event-loop lateness, model reset/row-change counts, queue/window geometry and screen DPI. No URLs, task identities, filenames, titles or credentials are collected. Product methods are not patched. Disk output occurs only after the event loop ends. Observation errors remain visible in the receipt and invalidate a measurement gate.

Lateness maxima and threshold counts cover all event ticks. Quantiles explicitly cover the retained rolling window (8192 samples), with retained/dropped counts and truncation metadata. Early stalls cannot disappear from the lifetime maximum. Initialization, finalization and output failures print only an exception type, preserve backend/QML cleanup and cannot produce a valid measurement receipt.

## Failure evidence and source gates

- `ftarget1010a`: 8 failed, 183 passed, 1 error. Preserved unchanged. A test helper rewrapped the existing Qt window via `item.window()` and invalidated its Python wrapper while the engine's C++ root remained alive. `fmenu-probe1010a/b` recorded the destruction stack and root pointer. Event routing now keeps the existing root wrapper for descendant controls; independent windows retain a separate target. No dependency change or product retry was used.
- Compact BT list rows caused twelve BT fixture rows to fit completely at 1920x1080, so the scrolling fixture needed sixteen held tasks. The first extension accidentally repeated a two-digit hex value into an invalid 80-character hash; `ftarget1010b` retains that failure. The final fixture uses sixteen valid distinct 40-character synthetic IDs; scrolling and minimum-visible-row assertions remain, including the eight-row BT target.
- Source regression and independent review results are recorded in `.cache/rc9`; full packaged GUI measurements are separate final candidate gates.
- `ftarget1010c`: 191 passed; `ftarget1010d`: 21 passed. Independent F review then identified two measurement P2 findings (rolling-window eviction and teardown isolation). Both are closed by the 17-pass `ftarget1010e` negative-control gate and the independent affected-path re-review PASS. These are source gates, not a packaged-GUI claim.

Public network field validation remains PARTIAL. A source QML gate or a packaged Host gate does not establish full MediaDock.exe GUI acceptance.
