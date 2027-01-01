"""The API as the page calls it, for the test_api_* files, and the ports and addresses a server test listens on."""

import socket

import pytest
from fastapi.testclient import TestClient

from ai_fact.api.app import create_app

PAGE = "http://127.0.0.1:8787"  # TestClient answers as a server on this host and port


def page_client(base_url: str = PAGE, origin: str | None = PAGE) -> TestClient:
    """Every request carries the page's Origin, as a browser adds it, so a POST passes the same-origin check.
    Its Host is base_url's host:port, as TestClient sends it, so every request passes the Host check."""
    return TestClient(create_app(), base_url=base_url, headers={"Origin": origin} if origin else {})


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


def ipv6() -> bool:
    """Whether this host has IPv6 loopback: a container may not."""
    try:
        with socket.socket(socket.AF_INET6) as s:
            s.bind(("::1", 0))
    except OSError:
        return False
    return True


NO_IPV6 = pytest.mark.skipif(not ipv6(), reason="this host has no IPv6 loopback")
# Where another app can hold a port that `localhost:<port>` reaches: each must count as taken
ADDRESSES = [
    pytest.param("127.0.0.1", id="loopback4"),
    pytest.param("0.0.0.0", id="wildcard4"),
    pytest.param("::1", id="loopback6", marks=NO_IPV6),
    pytest.param("::", id="wildcard6", marks=NO_IPV6),
]


def family(host: str) -> socket.AddressFamily:
    return socket.AF_INET6 if ":" in host else socket.AF_INET
