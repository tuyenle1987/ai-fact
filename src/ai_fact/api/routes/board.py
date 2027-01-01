"""A task's board: what its agents and the person posted, the task's numbers so far, and a person's post."""

from typing import Annotated, Any

from fastapi import APIRouter, Body

from ai_fact.api.routing import CompatRoute
from ai_fact.api.schemas import BoardPosted, Error, TaskBoard
from ai_fact.services import board

router = APIRouter(route_class=CompatRoute, tags=["board"])
PostBody = Annotated[Any, Body(description="{slug, key, text}: a person's post, at most 4000 characters")]


@router.get("/api/board", response_model=TaskBoard)
def read_board(slug: str = "", key: str = "") -> dict[str, Any]:
    return board.read_board(slug, key)


@router.post("/api/board", response_model=BoardPosted, responses={400: {"model": Error}, 403: {"model": Error}})
def post_board(body: PostBody = None) -> dict[str, Any]:
    return board.post_board(body.get("slug"), body.get("key"), body.get("text"))
