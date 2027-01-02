"""Requests and errors the way the old stdlib server handled them: a body is JSON whatever its Content-Type
and an empty one is {}; a query string parses as parse_qs did; an error is {"error": "..."}, 400 for a bad
POST (or DELETE) and 500 for a crash, never FastAPI's 422; a response carries only the fields its service set."""

import json
from collections.abc import Callable, Coroutine, Sequence
from typing import Annotated, Any, TypeVar
from urllib.parse import parse_qs

from fastapi import APIRouter, Body, Request, Response
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.datastructures import Headers, QueryParams
from starlette.exceptions import HTTPException
from starlette.routing import Match
from starlette.types import Scope

Endpoint = TypeVar("Endpoint", bound=Callable[..., Any])


def error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def describe(errors: Sequence[Any]) -> str:
    """Each validation error as `where: what`, with no traceback or code path in it."""
    return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in errors)


class CompatRequest(Request):
    @property
    def headers(self) -> Headers:
        # FastAPI parses JSON only under a JSON Content-Type; the old server read every body as JSON
        raw = [(k, v) for k, v in self.scope["headers"] if k != b"content-type"]
        return Headers(raw=[*raw, (b"content-type", b"application/json")])

    @property
    def query_params(self) -> QueryParams:
        # parse_qs, as before: a blank value counts as missing (the page sends key= and topic= empty),
        # and the first of a repeated name wins
        parsed = parse_qs(self.scope["query_string"].decode("latin-1"))
        return QueryParams([(name, values[0]) for name, values in parsed.items()])

    async def body(self) -> bytes:
        return await super().body() or b"{}"


class CompatRoute(APIRoute):
    def __init__(self, path: str, endpoint: Callable[..., Any], **kwargs: Any) -> None:
        kwargs["response_model_exclude_unset"] = True  # the old dicts left out what they didn't set
        super().__init__(path, endpoint, **kwargs)
        # the old server compared the whole request line (self.path == ...) for every route but the
        # startswith() ones, and those are exactly the ones that read a query: /api/ping?x=1 was a 404
        self.exact = not self.dependant.query_params

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        if self.exact and scope.get("query_string"):
            return Match.NONE, {}
        return super().matches(scope)

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def compat_handler(request: Request) -> Response:
            try:
                return await handle(CompatRequest(request.scope, request.receive))
            except (HTTPException, RequestValidationError):
                raise
            except ResponseValidationError as e:  # a file someone edited by hand: say what, not where in the code
                return error(500, describe(e.errors()))
            except ValueError as e:  # a bad value: the client's fault on a POST or a DELETE, a 500 on a GET as before
                return error(400 if request.method in ("POST", "DELETE") else 500, str(e))
            except Exception as e:  # answered here, not re-raised: the old server replied and logged nothing
                return error(500, str(e))

        return compat_handler


class AnyPath(CompatRoute):
    """Matches with any query string: the catch-all below stands in for the old server's last line."""

    def __init__(self, path: str, endpoint: Callable[..., Any], **kwargs: Any) -> None:
        super().__init__(path, endpoint, **kwargs)
        self.exact = False


def get_starting_with(router: APIRouter, path: str, **kwargs: Any) -> Callable[[Endpoint], Endpoint]:
    """GET `path` and every path that starts with it (/api/log, /api/logs, /api/log/x): the old server
    matched these with startswith(). Only `path` itself is in the OpenAPI schema."""

    def register(endpoint: Endpoint) -> Endpoint:
        router.get(path, **kwargs)(endpoint)
        router.get(path + "{rest:path}", include_in_schema=False, **kwargs)(endpoint)
        return endpoint

    return register


def unknown_post(body: Annotated[Any, Body()] = None) -> Response:
    """The old server read a POST's body before it looked at the path: bad JSON is a 400 on any path."""
    return error(404, "not found")


# included after every other router: a POST no route takes, or one with a query string an exact route refused
fallback = APIRouter(include_in_schema=False)
fallback.add_api_route("/{path:path}", unknown_post, methods=["POST"], route_class_override=AnyPath)


async def http_error(request: Request, exc: Exception) -> Response:
    """No route, and a GET to a POST's path (405), were both the old server's 404.
    A body that isn't even text (not UTF-8) is a 400 with the decoder's message, as json.loads gave it."""
    assert isinstance(exc, HTTPException)
    if exc.status_code in (404, 405):
        return error(404, "not found")
    if isinstance(exc.__cause__, ValueError):
        return error(exc.status_code, str(exc.__cause__))
    return error(exc.status_code, str(exc.detail))


async def bad_request(request: Request, exc: Exception) -> Response:
    """A body that isn't JSON: 400 with json.loads' own message, as before. A POST body is read as sent and
    each route reads it as the old handler did (body.get, str()), so a decode error is the only one expected."""
    assert isinstance(exc, RequestValidationError)
    cause = exc.__cause__
    return error(400, str(cause) if isinstance(cause, json.JSONDecodeError) else describe(exc.errors()))
