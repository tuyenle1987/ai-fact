"""Main Hall -> Playbooks: drafts, installed playbooks, terms, proposals, the clicks that act on them, and the
library of every playbook.

n stays text here: the service converts it, so a bad number is a 500, as memory's k is, not a 422.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Body

from ai_fact.api import routing
from ai_fact.api.routing import CompatRoute, get_starting_with
from ai_fact.api.schemas import Error, Library, LibraryText, Ok, PlaybooksOverview, PlaybookView, Refused
from ai_fact.library import NotFound
from ai_fact.services import playbooks

router = APIRouter(route_class=CompatRoute, tags=["playbooks"])
ActBody = Annotated[
    Any,
    Body(
        description="{action: install, discard, add-term, drop-term, apply, dismiss, apply-rule, dismiss-rule or remove-rule; id}"
    ),
]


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


@router.get("/api/playbooks/library", response_model=Library)
def search_library(q: str = "", n: str = "50") -> dict[str, Any]:
    return playbooks.search_library(q, n)


@router.get(
    "/api/playbooks/library/read",
    response_model=LibraryText,
    responses={
        404: {
            "model": Error,
            "description": "no such playbook, one that cannot be read, or one whose SKILL.md links out of its folder",
        }
    },
)
def read_library(slug: str = "") -> Any:
    try:
        return playbooks.read_library(slug)
    except NotFound as e:
        return routing.error(404, str(e))
