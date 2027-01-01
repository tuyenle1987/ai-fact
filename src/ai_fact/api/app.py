"""create_app() builds the FastAPI app: the page's 17 endpoints and the page itself. serve() runs it on 127.0.0.1.

All file generation happens in the browser: the server writes what the page sends (it only pins a plist's
ai-fact and drops unsafe tools from a run-spec) and starts the runner, so the JS generators stay the one
source of truth. Subprocesses take argv lists, never a shell string.
"""

import socket

import uvicorn
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

from ai_fact import paths
from ai_fact.api import guards, routing
from ai_fact.api.routes import board, install, memory, page, playbooks, runs, state, system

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
    for area in (system, state, install, runs, board, playbooks, memory, page):
        app.include_router(area.router)
    app.include_router(routing.fallback)  # after every route: any other POST still reads its body first
    return app


def serve(port: int = 8787) -> None:
    """`ai-fact serve`: quiet like the old server, which logged no requests."""
    paths.runs_dir().mkdir(parents=True, exist_ok=True)
    paths.logs_dir().mkdir(parents=True, exist_ok=True)
    sock = socket.create_server((HOST, port))  # bound before the banner, as before: a busy port fails here
    print(f"ai-fact on http://localhost:{port}  (ctrl-C to stop)", flush=True)
    server = uvicorn.Server(uvicorn.Config(create_app(), log_level="warning", access_log=False))
    try:
        server.run(sockets=[sock])
    except KeyboardInterrupt:  # uvicorn stops gracefully, then hands ctrl-C back
        print("\nbye")
