"""The advisor by the Main Hall: is Claude Code ready, its installer, its sign-in, the setup chat and clearing it."""

from typing import Annotated, Any

from fastapi import APIRouter, Body

from ai_fact.api import routing
from ai_fact.api.routing import CompatRoute
from ai_fact.api.schemas import AdvisorAnswer, AdvisorChat, AdvisorInstall, AdvisorLogin, AdvisorStatus, Error, Ok
from ai_fact.services import advisor

router = APIRouter(route_class=CompatRoute, tags=["advisor"])
IgnoredBody = Annotated[Any, Body(description="read as any POST's body is, then ignored: nothing of it is used")]
ChatBody = Annotated[Any, Body(description="{q}: the question, at most 4000 characters")]


def refusals(bad: str) -> dict[int | str, dict[str, Any]]:
    """A POST's 400 (why), its 403 from another site, and its 409 while one already runs."""
    busy = "one is already running"
    return {
        400: {"model": Error, "description": bad},
        403: {"model": Error},
        409: {"model": Error, "description": busy},
    }


@router.get("/api/advisor", response_model=AdvisorStatus)
def read_status() -> dict[str, Any]:
    return advisor.status()


@router.post(
    "/api/advisor/install",
    response_model=AdvisorInstall,
    responses=refusals("not macOS or Linux"),
)
def install(body: IgnoredBody = None) -> Any:
    try:
        return advisor.install()
    except advisor.Busy as e:
        return routing.error(409, str(e))


@router.post(
    "/api/advisor/login",
    response_model=AdvisorLogin,
    responses=refusals("Claude Code is not installed"),
)
def login(body: IgnoredBody = None) -> Any:
    try:
        return advisor.login()
    except advisor.Busy as e:
        return routing.error(409, str(e))


@router.post(
    "/api/advisor/chat",
    response_model=AdvisorAnswer | Error,
    responses=refusals("a blank or too long question"),
)
def chat(body: ChatBody = None) -> Any:
    try:
        return advisor.chat(body.get("q") if isinstance(body, dict) else None)
    except advisor.Busy as e:
        return routing.error(409, str(e))


@router.get("/api/advisor/chat", response_model=AdvisorChat)
def read_chat() -> dict[str, Any]:
    return advisor.so_far()


@router.delete(
    "/api/advisor/chat",
    response_model=Ok,
    responses={403: {"model": Error}, 409: {"model": Error, "description": "a turn is running"}},
)
def clear_chat() -> Any:
    try:
        return advisor.clear()
    except advisor.Busy as e:
        return routing.error(409, str(e))
