"""Agent memory and the system index: click-to-ask, a reasoned answer, an agent's chat and clearing it, the knowledge
tree and search.

k and since stay text here: the service converts them, so a bad number is the old 500, not a 422.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Body

from ai_fact.api import routing
from ai_fact.api.routing import CompatRoute, get_starting_with
from ai_fact.api.schemas import AgentChat, Error, KnowledgeTree, Ok, ReasonAnswer, Recall
from ai_fact.services import memory

router = APIRouter(route_class=CompatRoute, tags=["memory"])
ReasonBody = Annotated[
    Any,
    Body(description="{agent, q}: the agent and the question it answers from a copy of its session, else its memory"),
]


@get_starting_with(router, "/api/ask", response_model=Recall)
def ask(agent: str = "", q: str = "", k: str = "6", since: str | None = None) -> dict[str, Any]:
    return memory.ask(agent, q, k, since)


@get_starting_with(router, "/api/knowledge", response_model=KnowledgeTree | Recall)
def knowledge(space: str | None = None, topic: str | None = None, q: str = "", k: str = "50") -> dict[str, Any]:
    return memory.knowledge(space, topic, q, k)


@get_starting_with(router, "/api/search", response_model=Recall)
def search(
    q: str = "", k: str = "12", since: str | None = None, space: str | None = None, topic: str | None = None
) -> dict[str, Any]:
    return memory.search(q, k, since, space, topic)


@router.post(
    "/api/reason",
    response_model=ReasonAnswer | Error,
    responses={400: {"model": Error}, 409: {"model": Error, "description": "the agent is still answering"}},
)
def reason(body: ReasonBody = None) -> Any:
    try:
        return memory.reason(body.get("agent"), body.get("q"))
    except memory.Busy as e:
        return routing.error(409, str(e))


@router.get("/api/chat", response_model=AgentChat)
def read_chat(agent: str = "") -> dict[str, Any]:
    return memory.chat(agent)


@router.delete(
    "/api/chat",
    response_model=Ok,
    responses={
        400: {"model": Error, "description": "no agent"},
        403: {"model": Error},
        409: {"model": Error, "description": "the agent is still answering"},
    },
)
def clear_chat(agent: str = "") -> Any:
    try:
        return memory.clear(agent)
    except memory.Busy as e:
        return routing.error(409, str(e))
