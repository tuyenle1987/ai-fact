"""The API as the page calls it, for the test_api_* files."""

import socket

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
