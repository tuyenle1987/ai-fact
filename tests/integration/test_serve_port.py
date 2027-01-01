"""`ai-fact serve` on a port another app already holds, on 127.0.0.1, 0.0.0.0, ::1 or :: (localhost is ::1 first):
it starts nothing and opens no page. On a free port the page opens once the server listens."""

import contextlib
import errno
import json
import socket
import subprocess
import threading
import time
import urllib.request
from collections.abc import Iterator
from typing import Any

import pytest
import uvicorn

from ai_fact.api import app as server
from tests.conftest import Sandbox
from tests.integration.api_client import ADDRESSES, NO_IPV6, family, free_port
from tests.integration.helpers import AI_FACT


@contextlib.contextmanager
def holding(host: str) -> Iterator[int]:
    """Another app listening at host, on a port of its own that it yields. It never accepts: the kernel's queue
    takes a connect."""
    with socket.socket(family(host)) as s:
        s.bind((host, 0))
        s.listen()
        yield s.getsockname()[1]


def connects(host: str, port: int) -> bool:
    try:
        socket.create_connection((host, port), timeout=1).close()
    except OSError:
        return False
    return True


@pytest.fixture
def no_server(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Where the browser was sent; uvicorn must never start."""
    opened: list[str] = []
    monkeypatch.setattr(server.webbrowser, "open", opened.append)
    monkeypatch.setattr(uvicorn.Server, "run", lambda self, sockets: pytest.fail("a second server started"))
    return opened


@pytest.mark.parametrize("host", ADDRESSES)
def test_a_port_another_app_listens_on_is_refused_before_the_banner_and_opens_nothing(
    host: str, no_server: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with holding(host) as port, pytest.raises(server.PortInUse, match=f"^port {port} is already in use"):
        server.serve(port, open_page=True)
    assert capsys.readouterr().out == ""
    assert no_server == []


def test_a_port_bound_but_not_listening_is_refused_too(no_server: list[str]) -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))  # no connect reaches it: its bind is what fails
        with pytest.raises(server.PortInUse):
            server.serve(s.getsockname()[1], open_page=True)
    assert no_server == []


def test_a_bind_that_fails_for_another_reason_raises_that(
    no_server: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(*args: Any, **kwargs: Any) -> socket.socket:
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(server.socket, "create_server", refused)
    with pytest.raises(PermissionError):
        server.serve(free_port(), open_page=True)
    assert no_server == []


def test_the_page_opens_once_the_server_listens(monkeypatch: pytest.MonkeyPatch) -> None:
    port = free_port()
    seen: dict[str, Any] = {}
    opened = threading.Event()

    def browser(url: str) -> None:
        seen.update(url=url, listening=connects("127.0.0.1", port))
        opened.set()

    def run(self: uvicorn.Server, sockets: list[socket.socket]) -> None:
        assert opened.wait(10), "the page never opened"
        sockets[0].close()
        raise KeyboardInterrupt  # ctrl-C

    monkeypatch.setattr(server.webbrowser, "open", browser)
    monkeypatch.setattr(uvicorn.Server, "run", run)
    server.serve(port, open_page=True)
    assert seen == {"url": f"http://localhost:{port}", "listening": True}


@pytest.mark.parametrize(
    "host", [pytest.param("127.0.0.1", id="loopback4"), pytest.param("::1", id="loopback6", marks=NO_IPV6)]
)
def test_serve_open_on_a_busy_port_exits_1_says_why_and_opens_no_browser(sandbox: Sandbox, host: str) -> None:
    with holding(host) as port:
        argv = [AI_FACT, "serve", "--open", "--port", str(port)]
        r = subprocess.run(argv, capture_output=True, text=True, timeout=60, env=sandbox.env())
        assert connects(host, port), "the other app still has it"
    assert (r.returncode, r.stdout) == (1, "")
    assert r.stderr == (
        f"error: port {port} is already in use, by another app or an ai-fact started earlier: nothing was started. "
        "Start it on a free port: ai-fact serve --port <free port>\n"
    )
    assert not sandbox.browser_log.exists()


def test_serve_open_on_a_free_port_opens_the_page_it_serves(sandbox: Sandbox) -> None:
    port = free_port()
    argv = [AI_FACT, "serve", "--open", "--port", str(port)]
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=sandbox.env())
    try:
        for _ in range(100):
            if sandbox.browser_log.exists():
                break
            time.sleep(0.1)
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=5) as res:
            assert json.loads(res.read()) == {"ok": True}
    finally:
        p.terminate()
        p.communicate(timeout=10)
    assert sandbox.browser_log.exists(), "the page never opened"
    assert sandbox.browser_log.read_text() == f"http://localhost:{port}\n"
