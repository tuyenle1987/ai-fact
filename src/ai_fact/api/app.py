"""create_app() builds the FastAPI app: the page's 22 endpoints and the page itself. serve() runs it on 127.0.0.1.

All file generation happens in the browser: the server writes what the page sends (it only pins a plist's
ai-fact and drops unsafe tools from a run-spec) and starts the runner, so the JS generators stay the one
source of truth. Subprocesses take argv lists, never a shell string.
"""

import errno
import socket
import threading
import webbrowser

import uvicorn
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

from ai_fact import paths
from ai_fact.api import guards, routing
from ai_fact.api.routes import advisor, board, install, memory, page, playbooks, runs, state, system

HOST = "127.0.0.1"  # never another interface: the server is single-user and has no login


def create_app() -> FastAPI:
    app = FastAPI(
        title="ai-fact",
        summary="The local API behind the ai-fact page.",
        docs_url=None,  # only the page's endpoints: no docs pages, which would load scripts from a CDN
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,  # /api/ping/ was a 404, never a redirect
    )
    app.add_middleware(guards.SameOriginOnly)
    app.add_exception_handler(HTTPException, routing.http_error)
    app.add_exception_handler(RequestValidationError, routing.bad_request)
    for area in (system, state, install, runs, board, playbooks, memory, advisor, page):
        app.include_router(area.router)
    app.include_router(routing.fallback)  # after every route: any other POST still reads its body first
    return app


class PortInUse(Exception):
    """Something already listens on the port: serve starts nothing and opens no page."""

    def __init__(self, port: int) -> None:
        super().__init__(
            f"port {port} is already in use, by another app or an ai-fact started earlier: nothing was started. "
            "Start it on a free port: ai-fact serve --port <free port>"
        )


def serve(port: int = 8787, open_page: bool = False) -> None:
    """`ai-fact serve`: quiet like the old server, which logged no requests. The page opens only once the port
    is this server's."""
    paths.runs_dir().mkdir(parents=True, exist_ok=True)
    paths.logs_dir().mkdir(parents=True, exist_ok=True)
    sock = listen(port)  # before the banner, as before: a busy port fails here
    url = f"http://localhost:{port}"
    print(f"ai-fact on {url}  (ctrl-C to stop)", flush=True)
    if open_page:  # it listens already, so the browser's request waits in its queue until uvicorn takes it
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
    server = uvicorn.Server(uvicorn.Config(create_app(), log_level="warning", access_log=False))
    try:
        server.run(sockets=[sock])
    except KeyboardInterrupt:  # uvicorn stops gracefully, then hands ctrl-C back
        print("\nbye")


def listen(port: int) -> socket.socket:
    """HOST:port, bound and listening; PortInUse when anything answers on 127.0.0.1 or ::1 there. A bind alone
    misses some: create_server's SO_REUSEADDR lets macOS bind 127.0.0.1 beside another app's 0.0.0.0, and
    localhost resolves to ::1 first. Asking, not a bare bind, lets a restart reuse a port in TIME_WAIT."""
    if any(_answers(host, port) for host in (HOST, "::1")):
        raise PortInUse(port)
    try:
        return socket.create_server((HOST, port))
    except OSError as e:
        if e.errno != errno.EADDRINUSE:
            raise
        raise PortInUse(port) from e


def _answers(host: str, port: int) -> bool:
    """Whether something accepts a connection there: a refusal, a timeout or no IPv6 is nothing."""
    try:
        socket.create_connection((host, port), timeout=1).close()
    except OSError:
        return False
    return True
