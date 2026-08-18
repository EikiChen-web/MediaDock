"""Site adapter contracts and URL validation helpers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar
from urllib.parse import SplitResult, urlsplit

from mediadock.models.enums import CookieMode, ProxyMode, SiteType

if TYPE_CHECKING:
    from mediadock.models.settings import AppSettings


class InvalidUrlError(ValueError):
    """Raised when input is not an absolute, safe HTTP(S) URL."""


def parse_http_url(url: str) -> SplitResult:
    """Parse a user URL without DNS lookups or following redirects.

    Host matching always uses ``SplitResult.hostname`` rather than substring
    checks, so values such as ``youtube.com.attacker.example`` are not treated
    as YouTube.  Credentials and control characters are rejected because URLs
    are later persisted and shown in logs.
    """

    if not isinstance(url, str):
        raise InvalidUrlError("URL 必须是字符串")
    candidate = url.strip()
    if not candidate or any(ord(char) < 32 for char in candidate):
        raise InvalidUrlError("URL 为空或包含控制字符")
    if any(char.isspace() for char in candidate):
        raise InvalidUrlError("URL 中的空格必须进行编码")
    try:
        parsed = urlsplit(candidate)
        hostname = parsed.hostname
        port = parsed.port  # Validate malformed/non-numeric ports eagerly.
    except (TypeError, ValueError) as error:
        raise InvalidUrlError("URL 格式无效") from error
    del port
    if parsed.scheme.lower() not in {"http", "https"}:
        raise InvalidUrlError("仅支持 http 或 https URL")
    if not parsed.netloc or not hostname:
        raise InvalidUrlError("URL 缺少网站域名")
    if parsed.username is not None or parsed.password is not None:
        raise InvalidUrlError("URL 不应包含用户名或密码")
    try:
        ascii_hostname = hostname.rstrip(".").encode("idna").decode("ascii")
    except UnicodeError as error:
        raise InvalidUrlError("URL 域名无效") from error
    if not ascii_hostname or len(ascii_hostname) > 253:
        raise InvalidUrlError("URL 域名无效")
    return parsed


def hostname_from_url(url: str) -> str:
    parsed = parse_http_url(url)
    assert parsed.hostname is not None
    return parsed.hostname.lower().rstrip(".").encode("idna").decode("ascii")


def is_safe_http_url(url: str) -> bool:
    try:
        parse_http_url(url)
    except InvalidUrlError:
        return False
    return True


def domain_matches(hostname: str, domain: str, include_subdomains: bool = True) -> bool:
    hostname = hostname.lower().rstrip(".")
    domain = domain.lower().rstrip(".")
    return hostname == domain or (
        include_subdomains and hostname.endswith("." + domain)
    )


@dataclass(frozen=True)
class SitePolicy:
    site: SiteType
    display_name: str
    proxy_mode: ProxyMode
    cookie_mode: CookieMode
    proxy_required: bool = False
    proxy_url: str = ""


class SiteAdapter(ABC):
    """Declarative site recognition and default network policy."""

    site_type: ClassVar[SiteType]
    display_name: ClassVar[str]
    domains: ClassVar[tuple[str, ...]] = ()

    def matches(self, url: str) -> bool:
        try:
            hostname = hostname_from_url(url)
        except InvalidUrlError:
            return False
        return self.matches_hostname(hostname)

    # Compatibility with queue/controller terminology.
    can_handle = matches

    def matches_hostname(self, hostname: str) -> bool:
        return any(domain_matches(hostname, domain) for domain in self.domains)

    @abstractmethod
    def policy(self, settings: "AppSettings | None" = None, hostname: str = "") -> SitePolicy:
        raise NotImplementedError

    def network_policy(
        self, settings: "AppSettings | None" = None, hostname: str = ""
    ) -> SitePolicy:
        return self.policy(settings, hostname)

    def command_options(self) -> tuple[str, ...]:
        """Return site-owned yt-dlp options for analysis and downloads."""

        return ()


def detect_site(url: str) -> SiteType:
    # Local import prevents a base/registry import cycle.
    from mediadock.sites import detect_site as registry_detect_site

    return registry_detect_site(url)


def get_site_adapter(url: str) -> SiteAdapter:
    from mediadock.sites import get_site_adapter as registry_get_adapter

    return registry_get_adapter(url)


__all__ = [
    "InvalidUrlError",
    "SiteAdapter",
    "SitePolicy",
    "detect_site",
    "domain_matches",
    "get_site_adapter",
    "hostname_from_url",
    "is_safe_http_url",
    "parse_http_url",
]
