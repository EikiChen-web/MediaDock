"""Privacy-preserving network and local proxy checks.

Startup checks only attempt a TCP connection to a loopback address.  They do
not contact an IP-echo or other third-party service.  Explicit site tests are
represented as yt-dlp argument arrays and only run when the UI asks for one.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import ipaddress
import socket
import time
from typing import Any
from urllib.parse import urlsplit


YOUTUBE_CONNECTIVITY_TEST_URL = "https://www.youtube.com/watch?v=BaW_jenozKc"
BILIBILI_CONNECTIVITY_TEST_URL = "https://www.bilibili.com/video/BV1xx411c7mD"


@dataclass(frozen=True, slots=True)
class NetworkCheckResult:
    available: bool
    host: str
    port: int | None
    latency_ms: float | None = None
    message: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.available

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ConnectivityProbe:
    """An explicit, user-triggered yt-dlp connectivity probe."""

    program: str
    arguments: tuple[str, ...]
    site: str
    url: str

    @property
    def args(self) -> list[str]:
        return list(self.arguments)


class NetworkChecker:
    """Check only loopback TCP ports during normal health polling."""

    def __init__(self, timeout: float = 0.8) -> None:
        self.timeout = max(0.05, float(timeout))

    def check_proxy(
        self,
        proxy_url: str = "http://127.0.0.1:7897",
        timeout: float | None = None,
    ) -> NetworkCheckResult:
        try:
            host, port = parse_local_proxy_url(proxy_url)
        except ValueError as exc:
            return NetworkCheckResult(
                False,
                "",
                None,
                message="代理地址无效",
                error=str(exc),
            )
        return self.check_local_port(host, port, timeout=timeout)

    def check_local_port(
        self,
        host: str,
        port: int,
        *,
        timeout: float | None = None,
    ) -> NetworkCheckResult:
        if not is_loopback_host(host):
            return NetworkCheckResult(
                False,
                host,
                port,
                message="为保护隐私，自动检测仅允许本机代理地址",
                error="non_loopback_host",
            )
        if not isinstance(port, int) or not 1 <= port <= 65535:
            return NetworkCheckResult(
                False,
                host,
                port,
                message="代理端口无效",
                error="invalid_port",
            )

        started = time.perf_counter()
        try:
            with socket.create_connection(
                (host, port), timeout=self.timeout if timeout is None else max(0.05, timeout)
            ):
                pass
        except (OSError, TimeoutError) as exc:
            return NetworkCheckResult(
                False,
                host,
                port,
                latency_ms=(time.perf_counter() - started) * 1000.0,
                message="本地代理未启动或端口不可用",
                error=f"{type(exc).__name__}: {exc}",
            )
        return NetworkCheckResult(
            True,
            host,
            port,
            latency_ms=(time.perf_counter() - started) * 1000.0,
            message="本地代理端口可连接",
        )

    def youtube_proxy_available(self, proxy_url: str) -> bool:
        return self.check_proxy(proxy_url).available

    def is_proxy_available(
        self, proxy_url: str = "http://127.0.0.1:7897"
    ) -> bool:
        """Boolean instance API consumed by :class:`TaskQueue`."""

        return self.check_proxy(proxy_url).available

    @staticmethod
    def build_connectivity_probe(
        site: str,
        *,
        yt_dlp_path: str = "yt-dlp",
        proxy_url: str = "http://127.0.0.1:7897",
        url: str | None = None,
        socket_timeout: int = 20,
        direct: bool = False,
    ) -> ConnectivityProbe:
        """Build, but do not execute, an explicit site test.

        The URL is visible in the resulting object and can therefore be shown
        in UI copy before the user starts the test.
        """

        normalized = site.strip().lower()
        if normalized in {"youtube", "youtube_music", "youtube music"}:
            target = url or YOUTUBE_CONNECTIVITY_TEST_URL
            site_name = "youtube"
        elif normalized in {"bilibili", "bili"}:
            target = url or BILIBILI_CONNECTIVITY_TEST_URL
            site_name = "bilibili"
        else:
            if not url:
                raise ValueError("通用站点连通性测试必须明确提供 URL")
            target = url
            site_name = normalized or "generic"

        _validate_http_url(target)
        from mediadock.core.network_routing import resolve_route
        route = ["--proxy", resolve_route(target, "direct" if direct else "proxy", proxy_url)]
        arguments = (
            "--simulate",
            "--skip-download",
            "--no-warnings",
            "--no-color",
            "--socket-timeout",
            str(max(1, int(socket_timeout))),
            *route,
            "--",
            target,
        )
        return ConnectivityProbe(yt_dlp_path, tuple(arguments), site_name, target)


def parse_local_proxy_url(proxy_url: str) -> tuple[str, int]:
    text = (proxy_url or "").strip()
    if not text:
        raise ValueError("代理地址为空")
    parsed = urlsplit(text if "://" in text else f"http://{text}")
    if parsed.scheme.lower() not in {"http", "https", "socks4", "socks5", "socks5h"}:
        raise ValueError("不支持的代理协议")
    try:
        host = parsed.hostname or ""
        port = parsed.port
    except ValueError as exc:
        raise ValueError("代理端口无效") from exc
    if not host or port is None:
        raise ValueError("代理地址必须包含主机和端口")
    if parsed.username or parsed.password:
        # Credentials are not needed for a local listening-port check and
        # keeping them out of the result prevents accidental logging.
        pass
    if not is_loopback_host(host):
        raise ValueError("自动代理检测仅支持 127.0.0.1、::1 或 localhost")
    return host, port


def is_loopback_host(host: str) -> bool:
    normalized = (host or "").strip().strip("[]").lower()
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def check_proxy_port(proxy_url: str, timeout: float = 0.8) -> NetworkCheckResult:
    return NetworkChecker(timeout).check_proxy(proxy_url)


def is_proxy_available(proxy_url: str, timeout: float = 0.8) -> bool:
    return check_proxy_port(proxy_url, timeout).available


def _validate_http_url(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("连通性测试 URL 必须是完整的 HTTP(S) 地址")


__all__ = [
    "BILIBILI_CONNECTIVITY_TEST_URL",
    "YOUTUBE_CONNECTIVITY_TEST_URL",
    "ConnectivityProbe",
    "NetworkCheckResult",
    "NetworkChecker",
    "check_proxy_port",
    "is_loopback_host",
    "is_proxy_available",
    "parse_local_proxy_url",
]
