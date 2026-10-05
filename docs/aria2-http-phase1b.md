# Phase 1B: HTTP/HTTPS ordinary file downloads

Phase 1A accepted baseline: `9e5befbc5ee9caf3360ebdad403dc252d440ab87`.
The user confirmed its GUI acceptance before this phase. Beta3 sealed artifacts
remain independent and unchanged. This document describes Phase 1B changes;
Phase 1A documents retain their historical evidence and limitations.

## Product boundaries

The existing Queue -> Router -> video/file engine boundary remains. No video
download commands, progress parsing, archive flow or tool updater is replaced.
aria2 1.37.0 is an application-owned sidecar, resolved from bundled, user-local,
or explicit development roots; no PATH or user-entered executable fallback.
For Nuitka builds the sidecar root is the original launched EXE directory
(`sys.argv[0]`), never Qt's extraction directory; development-root environment
overrides are ignored in compiled tool resolution. Source runs retain Qt's root.
Diagnostics and the file dialog show its status without making video availability
depend on it. aria2 has no online update provider.

`file_downloads` has its own `default_connections` (1/4/8), `proxy_mode`
(direct/configured), and `http_proxy`. The file dialog saves these defaults.
Each task keeps its creation-time snapshot. YouTube settings/cookies do not
configure file transfers. Proxy URLs must be HTTP, without userinfo, path,
query or fragment; authenticated proxies are rejected, including old snapshots
at the network boundary. HTTP targets use forward proxying; HTTPS uses CONNECT
with certificate verification retained. Neither RPC nor direct transfers use
ambient proxy environment variables.

## File completion

On Windows the verified private work file is committed by `MoveFileExW` with
flags **0**. No replacement, cross-volume copy, delayed move, registry write,
or elevation is requested. A competing destination name causes failure and
preserves the work file. No `os.replace` or copy-overwrite fallback exists.
Only successful completion commits task state. UNC/remote/unknown drives fail
closed with a safe-completion error. Local FAT/exFAT no longer require hard links;
actual device compatibility remains unverified until tested on those filesystems.

API contract: [Microsoft MoveFileExW](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-movefileexw).

## Packaging and provenance

The formal source manifest includes aria2; staging requires its binary and all
seven upstream notice files. The staged manifest records its BUNDLED relative
path and actual binary hash. The fixed ZIP hash is a project input identity,
not an official signature (upstream digest is null). Prior media-tool records
and sealed packages are not updated.

Existing lifecycle protections remain: per-data-root ownership lock, random
loopback port/secret, Job Object and parent monitoring, stop confirmation,
attempt/session stale-event checks, paused DB restore and same-GID continuation.
The UI presents file transfer information only and never runs ffprobe or executes
the completed ordinary file. Copied details hide private paths and URL secrets.

The scope remains public GET files, up to 20 independent tasks. There is no
BT/magnet/Metalink entry, browser integration, authenticated website support,
arbitrary headers editor or aria2 updater.
