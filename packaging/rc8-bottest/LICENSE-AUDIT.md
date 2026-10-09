# RC8 packaging license audit

Scope: frozen candidate 38/38, supplementary notice collection, local controlled BOT TEST distribution. No claim of complete legal compliance or public release approval.

| Component | Evidence and supplied text | Remaining verification |
|---|---|---|
| MediaDock | Project MIT LICENSE copied unchanged | Product source frozen at supplied commit |
| GUI Python 3.12.14 | Frozen build-runtime aggregate LICENSE copied | Binary-specific embedded dependency inventory not reconstructed |
| Nuitka 4.1.3 | Build-environment runtime LICENSE / LICENSE / NOTICE copied | Build-environment directory includes test/build-only packages; it is not a binary SBOM |
| PySide6 / Shiboken / Qt 6.11.1 | Original installed license texts plus GPL3 and LGPL3 copied from Qt's exact tag | Wheel metadata provides LGPL/GPL alternatives; commercial-license reference alone does not establish a commercial license. Exact Qt module exceptions, replacement/relinking path and corresponding source availability not certified |
| BT Host / libtorrent 2.1.1 | Original candidate Python, native notices, libtorrent BSD license and inventory unchanged | Existing native notices retained, no new native build |
| aria2 1.37.0 | Original COPYING / OpenSSL / AUTHORS retained | Exact corresponding source/build recipe not supplied by this installer |
| FFmpeg / ffprobe 9.0.1 gyan essentials | Manifest identifies GPL3; GPL3 text supplemented | Original archive license was omitted from candidate; binary's enabled libraries and exact corresponding sources/build recipes not fully enumerated. No assertion that generic GPL text resolves all obligations |
| yt-dlp 2026.08.19 | Pinned upstream LICENSE and README with executable-license discussion supplemented | Core Unlicense does not apply to all bundled executable dependencies; GPL and other embedded notices need binary-specific completeness review |
| Deno 2.9.5 | Exact upstream MIT LICENSE copied | Transitive bundled dependency notices not fully enumerated |
| Inno Setup 6.7.3 | Original compiler-distribution license copied; official installer framework attribution retained | Compiler provision signature/SHA and portable scope recorded separately |

Primary references: [Qt for Python licenses](https://doc.qt.io/qtforpython-6/licenses.html), [FFmpeg legal](https://ffmpeg.org/legal.html), [yt-dlp pinned README](https://github.com/yt-dlp/yt-dlp/blob/2026.08.19/README.md), [Deno pinned license](https://github.com/denoland/deno/blob/v2.9.5/LICENSE.md). Per-file local/HTTPS provenance and SHA are in `licenses/license-provenance.json`. Candidate's original notices remain at their original relative paths. Supplemental notices are outside the strict BT native inventory.

Result: **TEXTS_SUPPLEMENTED_WITH_DISTRIBUTION_GAPS_DISCLOSED**. The package is unsigned and Pre-release / Testing. License text delivery is verified; complete redistribution obligations remain unproven. Do not publish this as a SEALED release or erase this limitation from downstream reports.
