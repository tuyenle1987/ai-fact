"""Install: write the skill, agent and launchd files the page generated, and the run-spec."""

from typing import Annotated, Any

from fastapi import APIRouter, Body

from ai_fact.api.routing import CompatRoute
from ai_fact.api.schemas import Error, Installed, Refused
from ai_fact.services import install as installer

router = APIRouter(route_class=CompatRoute, tags=["install"])
InstallBody = Annotated[Any, Body(description="{slug, files: [{path, content}], run}, read as the page sent it")]


@router.post(
    "/api/install",
    response_model=Installed | Refused,
    responses={400: {"model": Error, "description": "a path outside the slug's own files"}, 403: {"model": Error}},
)
def install(body: InstallBody = None) -> dict[str, Any]:
    return installer.install(body.get("slug", ""), body.get("files", []), body.get("run"))
