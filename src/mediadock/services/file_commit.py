"""Commit verified downloads without replacing an existing destination."""
from __future__ import annotations

import os
from pathlib import Path


def commit_download(part: Path, target: Path) -> None:
    """Windows same-volume rename, with neither replace nor copy fallback.

    MoveFileExW flags=0 fails if the destination exists, even when another
    writer creates it after validation. Unknown/remote drives fail closed.
    https://learn.microsoft.com/windows/win32/api/winbase/nf-winbase-movefileexw
    """
    if os.name != "nt":
        # Development-only POSIX behavior retains the prior no-overwrite rule.
        os.link(part, target)
        part.unlink()
        return
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    kernel.GetDriveTypeW.restype = wintypes.UINT
    def local_only(path):
        if not path.is_absolute() or path.drive.startswith("\\\\") or kernel.GetDriveTypeW(path.anchor) not in {2, 3, 6}:
            raise OSError("Current target filesystem does not support safe completion")
    # Reject known remote paths before resolving them or accessing their files.
    for path in (part, target):
        local_only(path)
    part, target = part.resolve(strict=True), target.parent.resolve(strict=True) / target.name
    for path in (part, target):
        local_only(path)
    if not part.is_file():
        raise OSError("Verified work file is unavailable")
    kernel.MoveFileExW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    kernel.MoveFileExW.restype = wintypes.BOOL
    if not kernel.MoveFileExW(str(part), str(target), 0):
        raise ctypes.WinError(ctypes.get_last_error())
