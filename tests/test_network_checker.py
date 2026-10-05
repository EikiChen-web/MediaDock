from __future__ import annotations

import socket

import pytest

from mediadock.core.network_checker import (
    BILIBILI_CONNECTIVITY_TEST_URL,
    YOUTUBE_CONNECTIVITY_TEST_URL,
    NetworkChecker,
    is_loopback_host,
    parse_local_proxy_url,
)
from mediadock.services.diagnostics import SystemDiagnostics


def test_parse_default_local_proxy() -> None:
    assert parse_local_proxy_url("http://127.0.0.1:7897") == ("127.0.0.1", 7897)
    assert parse_local_proxy_url("localhost:7897") == ("localhost", 7897)


@pytest.mark.parametrize("host", ["127.0.0.1", "127.4.3.2", "::1", "localhost"])
def test_loopback_addresses_are_allowed(host: str) -> None:
    assert is_loopback_host(host)


def test_remote_proxy_is_not_contacted_automatically(monkeypatch: pytest.MonkeyPatch) -> None:
    contacted = False

    def forbidden(*_args: object, **_kwargs: object) -> object:
        nonlocal contacted
        contacted = True
        raise AssertionError("socket should not be opened")

    monkeypatch.setattr(socket, "create_connection", forbidden)
    result = NetworkChecker().check_proxy("http://example.com:7897")

    assert not result.available
    assert not contacted
    assert "仅" in result.error or "仅" in result.message


def test_open_local_port_is_detected() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        result = NetworkChecker(timeout=0.2).check_proxy(f"http://127.0.0.1:{port}")

    assert result.available
    assert result.port == port
    assert result.latency_ms is not None


def test_system_diagnostics_never_opens_socket_for_remote_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contacted = False

    def forbidden(*_args: object, **_kwargs: object) -> object:
        nonlocal contacted
        contacted = True
        raise AssertionError("diagnostics must reject non-loopback proxies locally")

    monkeypatch.setattr(socket, "create_connection", forbidden)

    assert not SystemDiagnostics._proxy_available("http://proxy.example:7897")
    assert not contacted


def test_closed_local_port_reports_unavailable() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as temporary:
        temporary.bind(("127.0.0.1", 0))
        port = temporary.getsockname()[1]
    result = NetworkChecker(timeout=0.1).check_local_port("127.0.0.1", port)

    assert not result.available
    assert result.error


def test_youtube_connectivity_probe_is_explicit_and_uses_proxy() -> None:
    probe = NetworkChecker.build_connectivity_probe(
        "youtube", proxy_url="http://127.0.0.1:7897"
    )

    assert probe.url == YOUTUBE_CONNECTIVITY_TEST_URL
    assert probe.args[-1] == YOUTUBE_CONNECTIVITY_TEST_URL
    assert probe.args[probe.args.index("--proxy") + 1] == "http://127.0.0.1:7897"


def test_connectivity_probe_obeys_explicit_direct_route() -> None:
    probe = NetworkChecker.build_connectivity_probe("bilibili", direct=True)

    assert probe.url == BILIBILI_CONNECTIVITY_TEST_URL
    assert probe.args[-1] == BILIBILI_CONNECTIVITY_TEST_URL
    assert probe.args[probe.args.index("--proxy") + 1] == ""


def test_generic_connectivity_probe_requires_explicit_url() -> None:
    with pytest.raises(ValueError, match="明确提供 URL"):
        NetworkChecker.build_connectivity_probe("generic")
