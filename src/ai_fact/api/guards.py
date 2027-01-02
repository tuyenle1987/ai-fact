"""The checks in front of every route: the Host must name this server, only GET, POST and DELETE exist, a POST or
DELETE must come from this page and no request from another one. The server reads any body as JSON and /api/ask
writes on a GET, so these stop a cross-site form, <img> or fetch; binding 127.0.0.1 alone does not. Nor does it stop
DNS rebinding: a page whose own name resolves to 127.0.0.1 reads every GET as same-origin; its Host gives it away."""

import html
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler as Stdlib

from starlette.datastructures import Headers
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send


def origin_ok(scope: Scope) -> bool:
    """The page's own origin, on the port this server answers on: http://localhost:<port> or http://127.0.0.1:<port>."""
    origin = Headers(scope=scope).get("origin")
    server = scope.get("server")
    port = server[1] if server else None
    return bool(origin) and origin in (f"http://localhost:{port}", f"http://127.0.0.1:{port}")


def host_ok(scope: Scope) -> bool:
    """This server's own name, on the port it answers on: localhost:<port> or 127.0.0.1:<port>. Exactly one Host,
    so the answer never depends on which of two the server's parser passed on."""
    server = scope.get("server")
    port = server[1] if server else None
    hosts = Headers(scope=scope).getlist("host")
    return len(hosts) == 1 and hosts[0] in (f"localhost:{port}", f"127.0.0.1:{port}")


def cross_site(scope: Scope) -> bool:
    """A browser sent this for another page: an Origin that is not this page's, or a Sec-Fetch-Site other than
    same-origin or none (typed in, a bookmark). A cross-site <img> or link sends no Origin, only Sec-Fetch-Site."""
    headers = Headers(scope=scope)
    foreign = "origin" in headers and not origin_ok(scope)
    return foreign or headers.get("sec-fetch-site", "none") not in ("same-origin", "none")


def unsupported(method: str) -> Response:
    """What the stdlib server sent for a method it had no do_<METHOD> for: its HTML error page.
    The ASGI server drops the body of a HEAD reply and keeps its headers, as send_error did."""
    status = HTTPStatus.NOT_IMPLEMENTED
    page = Stdlib.error_message_format % {
        "code": status.value,
        "message": html.escape(f"Unsupported method ({method!r})", quote=False),
        "explain": html.escape(status.description, quote=False),
    }
    headers = {"Content-Type": Stdlib.error_content_type, "Connection": "close"}
    return Response(page.encode("UTF-8", "replace"), status.value, headers=headers)


class SameOriginOnly:
    """Pure ASGI, before routing and before the body is read: an unknown POST from another origin is a 403 too."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            if not host_ok(scope):  # first, for every method and path: a GET reads saved state and /api/ask writes
                await JSONResponse({"error": "host not allowed (local only)"}, 403)(scope, receive, send)
                return
            method = scope["method"]
            if method not in ("GET", "POST", "DELETE"):
                await unsupported(method)(scope, receive, send)
                return
            if (method != "GET" and not origin_ok(scope)) or cross_site(scope):
                await JSONResponse({"error": "origin not allowed (same-origin only)"}, 403)(scope, receive, send)
                return
        await self.app(scope, receive, send)
