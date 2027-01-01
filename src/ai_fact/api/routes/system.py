"""Is the server up, how many agents this machine can hold, and Claude Code's usage meters."""

from typing import Any

from fastapi import APIRouter

from ai_fact.api.routing import CompatRoute
from ai_fact.api.schemas import Limits, Ok, Usage
from ai_fact.services import system

router = APIRouter(route_class=CompatRoute, tags=["system"])


@router.get("/api/ping", response_model=Ok)
def ping() -> dict[str, Any]:
    return {"ok": True}


@router.get("/api/limits", response_model=Limits)
def limits() -> dict[str, Any]:
    return system.limits()


@router.get("/api/usage", response_model=Usage)
def usage() -> dict[str, Any]:
    return system.usage()
