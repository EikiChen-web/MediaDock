# MediaDock project-local tools

This directory is the development-only media-tool boundary. The executables in
the child directories are intentionally ignored by Git; `manifest.json` records
the exact release assets, checksums, licences, and download timestamps used by
the current workspace.

Expected layout:

```text
tools/
├─ manifest.json
├─ yt-dlp/yt-dlp.exe
├─ ffmpeg/ffmpeg.exe
├─ ffmpeg/ffprobe.exe
└─ deno/deno.exe
```

Run `scripts/dev_shell.ps1` before development work. It adds these directories
to the front of `PATH` for the current PowerShell process only and sets
`MEDIADOCK_PROJECT_ROOT`, which also lets MediaDock resolve these exact files
without hard-coding the checkout path.

Resolution order in development mode is:

1. an existing absolute path explicitly configured by the user;
2. the executable under this project-local `tools` directory;
3. a normal `PATH` lookup.

MediaDock classifies these binaries as `project_local` (displayed as “项目本地工具”).
It probes their versions but never sends them to `winget upgrade`. Updating them
is a deliberate project-maintenance operation: verify a pinned upstream release
and its SHA-256, replace only the corresponding ignored binary, then update
`manifest.json`.

Do not copy binaries from another project, install them through WinGet, or add
these directories to the Windows machine or user `PATH`.
