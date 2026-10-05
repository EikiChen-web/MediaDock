# Phase 1B candidate validation — 2026-10-05

## Identity and authority

- Branch: `feature/aria2-http`.
- Accepted Phase 1A commit: `9e5befbc5ee9caf3360ebdad403dc252d440ab87`
  (`Add aria2 HTTP download prototype`); worktree was clean immediately afterward.
- Candidate: `dist/candidates/MediaDock-HTTP-P1B-RC1-20261005a`.
- Build source snapshot SHA256:
  `093475f03f1ca398264c6657e761be7c5b409a7e14f068df9fe459ce6d7040ca`.
- Build started `2026-10-05T07:47:00.164733+00:00`, finished
  `2026-10-05T07:52:10.525201+00:00`.
- EXE: 119961088 bytes, SHA256
  `b434b80e4bffc7a8f2e2eb520dd29718c1aec22cac33767a8030e2304b6c9ccd`.
- Packaged manifest SHA256:
  `dafe3574fbb4ea8da0995108a71e3606e07006ec6d2dc939c0b494b87c79d2b9`.

The candidate was built from the Phase 1B worktree atop the Phase 1A commit,
before the requested final Phase 1B commit. All files in that build snapshot
remained byte-identical through testing and final verification. This validation
report is the only additional source-controlled file authored after the build;
it does not enter the executable. The commit adding this report seals those
tested implementation bytes. Git's normal text EOL filter is distinct from the
raw working-file SHA256 snapshot.

Build/staging passed. The package contains 14 files: EXE, five tool binaries,
the manifest and seven aria2 upstream notices. Full package path/size/SHA256
inventory is retained at `.cache/p1b-build-20261005a/package-files.json`.
Build arguments, source inventories and result are in the same evidence folder.

## Bundled tools

| Tool | Version | Binary SHA256 |
| --- | --- | --- |
| aria2 | 1.37.0 | `be2099c214f63a3cb4954b09a0becd6e2e34660b886d4c898d260febfe9d70c2` |
| yt-dlp | 2026.08.19 | `66674953fe251b89f4d08c5f0e35e0728679bd67ab3d7d05c0562af101dd3e7a` |
| FFmpeg | 9.0.1-essentials_build-www.gyan.dev | `72a489eccd008c2ec2c0a5856c5c75bc3d8bbfa90166c4566865c246445e6aa3` |
| ffprobe | 9.0.1-essentials_build-www.gyan.dev | `19202b23c0043f15ad1b7bce2344f406fd52bd6efd8f995ce02e7392a1cec52f` |
| Deno | 2.9.5 | `98f8c2a2d470e4ccb04c935c86ff8050817d877762aec5eaeeb9e409ccb3b9fd` |

Every staged binary was executed for version verification. The previous four
tool input records remained unchanged. aria2 ZIP size is 2475379 bytes, SHA256
`67d015301eef0b612191212d564c5bb0a14b5b9c4796b76454276a4d28d9b288`;
its binary is 5649408 bytes. This is the project-pinned input identity, not an
official signature verification; upstream asset digest is null.

## Automated gates

| Gate | Result / evidence |
| --- | --- |
| Initial targeted product/UI/staging/settings | 46 passed, `.cache/p1b-t1.xml` |
| Final targeted product/worker/proxy/CONNECT | 32 passed, `.cache/p1b-t3.xml` |
| Complete pytest, including Beta3 regression and Queue/router/lifecycle | 553 passed, 1 opt-in skip, `.cache/p1b-full1.xml` |
| Explicit public HTTPS gate | 1 passed, `.cache/p1b-https1.xml` |
| PowerShell suite | 20 passed; process-local temp `.cache/p1b-ps1` |
| QML Light/Dark | Existing six theme cases plus two ordinary-file cases passed in full pytest |
| Direct source/offscreen smoke | Exit 0, `.cache/p1b-source-smoke1` |
| Normal-user packaged/offscreen smoke | Actual process exit 0, empty stderr, `.cache/p1b-smoke2` |
| Build/staging/binary versions/manifest hashes | PASS, `.cache/p1b-build-20261005a/result.json` |
| Final package, build-source, protected history and lifecycle comparison | PASS, `.cache/p1b-final-verification.json` |
| Diff whitespace validation | PASS |

Windows finalization tests ran on real NTFS: absent target succeeds; existing
target and a target created between the check and move remain unchanged;
failed moves preserve the work file. Successful final bytes/hash match.

Proxy E2E used an isolated loopback HTTP proxy and origin, never the user's
proxy port. Forwarded Range/multiple connections/final hash passed; direct mode
and RPC bypassed ambient proxy variables. Unreachable/error proxy responses
failed without direct fallback. Verified local TLS through CONNECT passed with
hostname checking and CERT_REQUIRED retained; invalid-certificate rejection
also passed. No system trust store was modified.

The intermediate `.cache/p1b-t2.xml` is a preserved collection failure: a new
test imported `ToolUpdateRelease` from the wrong module. The import was corrected,
collection and independent review passed, and the new t3/full runs passed.
It is not counted as a passing run. Disabling pytest's cache plugin in the public
HTTPS invocation produced an innocuous unknown-cache_dir warning; the test passed.

## Actual packaged GUI / lifecycle

The original candidate EXE ran under a normal user with independent data, TEMP,
downloads, QML and shader caches under `.cache/p1b-gui-20261005a`. No source root
or Python environment override was supplied, and PATH was unchanged. A temporary
independently reviewed host kept the local Range origin available across restarts.
`events.json` contains DB snapshots, owned executable identities, requests and hashes.

- GUI and ordinary-file dialog started; dialog reported aria2 1.37.0 / bundled.
  Actual child executable was the candidate's `tools/aria2/aria2c.exe`, outside
  the changing onefile extraction path. It was not the developer or PATH binary.
- `normal.bin`: real four-connection Range transfer, pause, resume, normal exit
  while downloading, no owned process afterward, relaunch paused by default,
  resume and complete. Task ID `8976c741-0ffb-4b20-82f8-d8577fd5d26e` and GID
  `eb7e8c42e1b7a952` were retained across attempts 1, 2 and 3.
- `crash.bin`: GUI process alone was forcibly terminated during real transfer.
  aria2 exited automatically; `orphan_pids` was empty, with no helper cleanup.
  Relaunch restored paused; same task ID `3d312646-f1b7-4e53-b684-8ec503982f1c`
  and GID `982f376b9babfab7` resumed in attempt 2 and completed.
- Packaged YouTube analysis of `https://www.youtube.com/watch?v=jNQXAC9IVRw`
  returned **Me at the zoo**, author **jawed**, duration **00:19**, thumbnail and
  single-video metadata. No video media download was performed.
- `check.bin`: updater **Check all** was actually invoked during its single-
  connection download. UI showed remote checking and the correct bundled paths
  and current versions; file progress continued and completed. Check-only did
  not block the task. GitHub returned **HTTP 403**, correctly represented as
  CHECK_UNAVAILABLE, not UP_TO_DATE. FFmpeg/Deno have no remote provider.
  This verifies concurrency and safe error reporting, not remote version success.
- Task Details displayed ordinary-file identity, aria2 engine, connection count,
  byte totals, ETag, route, GID and attempt, without video/ffprobe controls.
- All three completed files were 12582912 bytes with SHA256
  `8b54debaa89f78212f6afb00c7ebb2780f3604c4caa8c97c395576a50d5d6a6a`.
- Final normal GUI exit code was 0. No owned processes remained; the fixture
  host stopped with exit 0. Computer Use sessions were reset after each GUI burst.

**Packaged update-busy: NOT_EXECUTED.** The user explicitly accepted the real
ToolUpdateService worker plus aria2 source integration gate as its replacement.
`test_real_service_worker_gate_controls_file_engine` proves update activity blocks
file startup and check-only permits it. No packaged test control hook or actual
tool update was added/executed. This exception is not described as packaged PASS.

## Review, protection and limitations

Independent Phase 1B-only blocker review passed: bundled identity, no-overwrite
completion, proxy routing, packaged resolution, lifecycle/privacy and video
regression. No P0/P1 blocker was found. The candidate's complete file set and
hashes remained identical after GUI testing. Existing beta1/beta2/beta3 tag objects
and targets, all three old archive hashes, and sealed Beta3 R4 EXE/manifest hashes
were rechecked unchanged. No tag, archive or push was performed.

FAT/exFAT hardware compatibility remains unverified; the Windows implementation
no longer requires hard links. UNC/remote/unknown drives fail closed and retain
work files. Scope is public HTTP/HTTPS GET and unauthenticated HTTP proxy only;
no website cookies, proxy userinfo, BT/magnet/Metalink UI, browser integration,
arbitrary headers or aria2 updater. Final human GUI acceptance remains pending.

Final implementation state: **READY_FOR_HTTP_DOWNLOAD_FINAL_GUI**, subject to
the documented user-accepted source-gate substitution and recorded remote 403.
