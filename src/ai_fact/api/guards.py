"""The checks in front of every route, as the old server made them: only GET and POST exist, and a POST must
come from this page. The server reads any body as JSON, so the Origin check is what stops a cross-site form,
a text/plain post or another page's fetch; binding 127.0.0.1 alone does not."""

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
            method = scope["method"]
            if method not in ("GET", "POST"):
                await unsupported(method)(scope, receive, send)
                return
            if method == "POST" and not origin_ok(scope):
                await JSONResponse({"error": "origin not allowed (same-origin only)"}, 403)(scope, receive, send)
                return
        await self.app(scope, receive, send)
