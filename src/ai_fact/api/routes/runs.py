"""Runs: start one, tail its log, and what finished runs and running steps reported."""

from typing import Annotated, Any

from fastapi import APIRouter, Body

from ai_fact.api.routing import CompatRoute, get_starting_with
from ai_fact.api.schemas import Error, ProgressBoard, Refused, RunHistory, RunLog, RunStarted
from ai_fact.services import runs

router = APIRouter(route_class=CompatRoute, tags=["runs"])
RunBody = Annotated[Any, Body(description='{slug, key, context}: context is the "Run it on" text')]


@router.post("/api/run", response_model=RunStarted | Refused, responses={400: {"model": Error}, 403: {"model": Error}})
def start_run(body: RunBody = None) -> dict[str, Any]:
    return runs.start_run(body.get("slug", ""), body.get("key", ""), body.get("context"))


@router.get("/api/runs", response_model=RunHistory)
def history(since: str | None = None) -> list[Any]:
    # since (ms) stays text as in the memory routes, so a bad number is the same 500 as theirs
    return runs.history(since_ms=float(since) if since else None)


@get_starting_with(router, "/api/log", response_model=RunLog)
def log(slug: str = "", key: str = "") -> dict[str, Any]:
    return runs.read_log(slug, key)


@router.get("/api/progress", response_model=ProgressBoard)
def progress() -> dict[str, Any]:
    return runs.latest_progress()
