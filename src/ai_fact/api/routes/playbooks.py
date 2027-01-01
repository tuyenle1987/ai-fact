"""Main Hall -> Playbooks: drafts, installed playbooks, terms, proposals, and the clicks that act on them."""

from typing import Annotated, Any

from fastapi import APIRouter, Body

from ai_fact.api.routing import CompatRoute, get_starting_with
from ai_fact.api.schemas import Error, Ok, PlaybooksOverview, PlaybookView, Refused
from ai_fact.services import playbooks

router = APIRouter(route_class=CompatRoute, tags=["playbooks"])
ActBody = Annotated[Any, Body(description="{action: install, discard, add-term, drop-term, apply or dismiss; id}")]


@router.get("/api/playbooks", response_model=PlaybooksOverview)
def overview() -> dict[str, Any]:
    return playbooks.overview()


@get_starting_with(router, "/api/playbooks/view", response_model=PlaybookView | Error)
def view(slug: str = "") -> dict[str, Any]:
    return playbooks.view(slug)


@router.post(
    "/api/playbooks/act", response_model=Ok | Refused, responses={400: {"model": Error}, 403: {"model": Error}}
)
def act(body: ActBody = None) -> dict[str, Any]:
    return playbooks.act(str(body.get("action", "")), str(body.get("id", "")))
