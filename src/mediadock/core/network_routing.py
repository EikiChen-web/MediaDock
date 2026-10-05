"""Resolve the application's explicit HTTP route without site-specific rules."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit


def resolve_route(url_or_host: str, default_route: str, proxy_url: str) -> str:
    """Return a proxy URL, or an empty string for explicit direct access."""
    value = str(url_or_host).strip()
    host = urlsplit(value).hostname if "://" in value else value.strip("[]")
    host = (host or "").lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return ""
    try:
        if ipaddress.ip_address(host).is_loopback:
            return ""
    except ValueError:
        pass
    if default_route == "direct":
        return ""
    if default_route != "proxy":
        raise ValueError("网络策略必须为 proxy 或 direct")
    if not str(proxy_url).strip():
        raise ValueError("尚未配置 HTTP 代理")
    return str(proxy_url).strip()
