"""Provider contract for resolver-scoped media-tool updates.

The service deliberately knows nothing about a particular hosting provider.
Providers return verified release metadata and write an asset only to the
destination supplied by the service.  The service owns all path validation,
hash checking and replacement semantics.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class ToolUpdateProviderError(RuntimeError):
    """Raised when a provider cannot obtain or materialize an asset."""


@dataclass(frozen=True, slots=True)
class ToolUpdateAsset:
    """One release asset and its expected content hash."""

    name: str
    sha256: str
    size_bytes: int | None = None


@dataclass(frozen=True, slots=True)
class ToolUpdateRelease:
    """Provider-neutral release metadata."""

    tool_key: str
    version: str
    assets: tuple[ToolUpdateAsset, ...]
    source: str = ""

    def asset_map(self) -> dict[str, ToolUpdateAsset]:
        return {asset.name.casefold(): asset for asset in self.assets}


class ToolUpdateProvider(Protocol):
    """Minimal provider interface used by :class:`ToolUpdateService`."""

    def get_latest_version(
        self, tool_key: str, current_version: str
    ) -> ToolUpdateRelease | None:
        """Return the latest release, or ``None`` when no release is known."""

    def download_asset(
        self,
        tool_key: str,
        release: ToolUpdateRelease,
        asset: ToolUpdateAsset,
        destination: Path,
    ) -> None:
        """Write one asset to the supplied temporary destination."""


class NullToolUpdateProvider:
    """Safe default which performs no network access or update."""

    supported_tools: tuple[str, ...] = ()

    def get_latest_version(
        self, _tool_key: str, _current_version: str
    ) -> ToolUpdateRelease | None:
        return None

    def download_asset(
        self,
        _tool_key: str,
        _release: ToolUpdateRelease,
        _asset: ToolUpdateAsset,
        _destination: Path,
    ) -> None:
        raise ToolUpdateProviderError("没有配置工具更新提供方")


__all__ = [
    "NullToolUpdateProvider",
    "ToolUpdateAsset",
    "ToolUpdateProvider",
    "ToolUpdateProviderError",
    "ToolUpdateRelease",
]
