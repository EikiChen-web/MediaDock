"""Public, stable yt-dlp releases; no credentials, catalog cache or self-update."""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import re
from threading import Event
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .tool_update_provider import (
    ToolUpdateAsset, ToolUpdateProviderError, ToolUpdateRelease,
)


_RELEASE_ROOT = "https://github.com/yt-dlp/yt-dlp/releases/"
_MAX_METADATA = 2 * 1024 * 1024
_MAX_BINARY = 256 * 1024 * 1024


def _public_github_url(url: str) -> bool:
    parsed = urlsplit(url)
    return (
        parsed.scheme == "https"
        and parsed.hostname in {
            "api.github.com", "github.com", "release-assets.githubusercontent.com",
            "objects.githubusercontent.com",
        }
        and not parsed.username and not parsed.password
        and parsed.port in (None, 443)
    )


class _GitHubRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _public_github_url(newurl):
            raise ToolUpdateProviderError("更新源重定向地址不受信任")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class GitHubYtDlpUpdateProvider:
    supported_tools = ("yt-dlp",)
    """Synchronous contract, invoked by ToolUpdateService's single worker.

    Trust comes from the official HTTPS API's sha256 digest, never from
    hashing an unverified download. Missing digests fail closed.
    """

    endpoint = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"

    def __init__(self, *, open_url=None) -> None:
        self._open_url = open_url or build_opener(_GitHubRedirects()).open
        self._cancelled = Event()

    def cancel(self) -> None:
        self._cancelled.set()

    def _read(self, url: str, limit: int, *, destination: Path | None = None) -> bytes:
        deadline = monotonic() + (120 if destination is not None else 30)
        request = Request(url, headers={
            "User-Agent": "MediaDock-tool-updater",
            "Accept": "application/octet-stream" if destination else "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        chunks: list[bytes] = []
        handle = None
        try:
            if self._cancelled.is_set():
                raise ToolUpdateProviderError("更新检查已停止")
            with self._open_url(request, timeout=10) as response:
                if response.status != 200 or not _public_github_url(response.geturl()):
                    raise ToolUpdateProviderError("更新源未返回有效 HTTPS 响应")
                if destination is not None:
                    handle = destination.open("xb")
                size = 0
                while True:
                    if self._cancelled.is_set() or monotonic() > deadline:
                        raise ToolUpdateProviderError("更新请求已停止或超时")
                    # One socket read per iteration; a slow peer cannot hide
                    # an unbounded series of reads inside one chunk request.
                    chunk = response.read1(64 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > limit:
                        raise ToolUpdateProviderError("更新响应超过大小限制")
                    if handle is not None:
                        handle.write(chunk)
                    else:
                        chunks.append(chunk)
            return b"".join(chunks)
        except HTTPError as exc:
            # Do not expose redirect URLs, headers or proxy credentials.
            raise ToolUpdateProviderError(f"GitHub HTTP {exc.code}") from None
        except ToolUpdateProviderError:
            raise
        except Exception as exc:
            raise ToolUpdateProviderError(f"GitHub 请求失败：{type(exc).__name__}") from None
        finally:
            if handle is not None:
                handle.close()

    @staticmethod
    def parse_release(payload: object) -> ToolUpdateRelease:
        if not isinstance(payload, dict):
            raise ToolUpdateProviderError("GitHub release metadata 无效")
        if payload.get("draft") is not False or payload.get("prerelease") is not False:
            raise ToolUpdateProviderError("更新源不是公开稳定版")
        version = payload.get("tag_name")
        if not isinstance(version, str) or not re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", version):
            raise ToolUpdateProviderError("yt-dlp stable tag 无效")
        try:
            date.fromisoformat(version.replace(".", "-"))
        except ValueError:
            raise ToolUpdateProviderError("yt-dlp stable tag 日期无效") from None
        source = _RELEASE_ROOT + "tag/" + version
        if payload.get("html_url") != source:
            raise ToolUpdateProviderError("release 地址不是官方公开地址")
        assets = payload.get("assets")
        if not isinstance(assets, list):
            raise ToolUpdateProviderError("release 缺少资产列表")
        matches = [a for a in assets if isinstance(a, dict) and a.get("name") == "yt-dlp.exe"]
        if len(matches) != 1:
            raise ToolUpdateProviderError("release 缺少唯一 yt-dlp.exe 资产")
        asset = matches[0]
        digest, size = asset.get("digest"), asset.get("size")
        if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
            raise ToolUpdateProviderError("yt-dlp.exe 缺少可信 SHA256 digest")
        if type(size) is not int or not 0 < size <= _MAX_BINARY:
            raise ToolUpdateProviderError("yt-dlp.exe 资产大小无效")
        if asset.get("browser_download_url") != _RELEASE_ROOT + "download/" + version + "/yt-dlp.exe":
            raise ToolUpdateProviderError("yt-dlp.exe 下载地址不是官方资产地址")
        return ToolUpdateRelease("yt-dlp", version, (
            ToolUpdateAsset("yt-dlp.exe", digest[7:].lower(), size),
        ), source)

    def get_latest_version(self, tool_key: str, current_version: str) -> ToolUpdateRelease | None:
        if tool_key != "yt-dlp":
            return None
        raw = self._read(self.endpoint, _MAX_METADATA)
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeError):
            raise ToolUpdateProviderError("GitHub release JSON 无效") from None
        return self.parse_release(payload)

    def download_asset(self, tool_key: str, release: ToolUpdateRelease,
                       asset: ToolUpdateAsset, destination: Path) -> None:
        if (tool_key != "yt-dlp" or release.tool_key != tool_key
                or not re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", release.version)
                or release.source != _RELEASE_ROOT + "tag/" + release.version
                or asset.name != "yt-dlp.exe" or asset not in release.assets
                or type(asset.size_bytes) is not int or not 0 < asset.size_bytes <= _MAX_BINARY):
            raise ToolUpdateProviderError("不支持的下载资产")
        self._read(_RELEASE_ROOT + "download/" + release.version + "/yt-dlp.exe",
                   asset.size_bytes, destination=destination)


__all__ = ["GitHubYtDlpUpdateProvider"]
