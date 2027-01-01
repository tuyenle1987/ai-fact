"""The page's saved state: read on load, written as the page changes."""

from typing import Any

from fastapi import APIRouter

from ai_fact.api.routing import CompatRoute
from ai_fact.api.schemas import Error, Ok, State
from ai_fact.services import state

router = APIRouter(route_class=CompatRoute, tags=["state"])


@router.get("/api/state", response_model=State)
def read_state() -> Any:
    return state.load()


@router.post("/api/state", response_model=Ok, responses={400: {"model": Error}, 403: {"model": Error}})
def save_state(doc: State | None = None) -> dict[str, Any]:
    state.save(None if doc is None else doc.root)  # a JSON null was saved as null, as before
    return {"ok": True}
