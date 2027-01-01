"""Agent memory and the system index, as the page asks for them: recall, a reasoned answer, the knowledge tree, search.

Numbers arrive as the query string's text and are converted here, as the old handler did: a bad one raises.
"""

import contextlib
import subprocess
from typing import Any

from ai_fact import claude, memory, orchestrator, paths
from ai_fact.services.names import clean_slug

SYSTEM = "__system__"  # the system-wide index's scope in the memory table


def ask(agent: str, query: str = "", k: str = "6", since: str | None = None) -> dict[str, Any]:
    """An agent's memories for the click-to-ask panel."""
    res = memory.recall(agent, query, k=int(k), since_days=float(since) if since else None)
    if agent:  # asking is itself remembered — the agent keeps the whole conversation
        label = query or (f"recent {since}d" if since else "recent")
        ans = "; ".join(r["text"][:120] for r in res.get("results", [])[:2]) or "(nothing yet)"
        with contextlib.suppress(Exception):
            memory.remember(agent, f"Q: {label} — A: {ans}", {}, kind="qa")
    return res


def reason(agent: str | None, q: str | None) -> dict[str, Any]:
    """Let an agent actually REASON about a question: a copy of its own session answers when it has one (mode
    "session"), else its persona + recalled memory go into `claude -p` (mode "memory"). A prose answer either way."""
    agent = (agent or "").strip()
    q = (q or "").strip()
    if not agent or not q:
        return {"error": "agent and question required"}
    side = orchestrator.side_question(agent, q)
    if side is not None:
        with contextlib.suppress(Exception):
            memory.remember(agent, f"Q: {q} — A(reasoned): {side[:300]}", {}, kind="qa")
        return {"agent": agent, "answer": side, "used": 0, "mode": "session"}
    rec = memory.recall(agent, q, k=8)
    mem_txt = "\n".join(f"- [{r['at']}] {r['text']}" for r in rec.get("results", [])) or "(no memory yet)"
    persona = ""
    af = paths.agents_dir() / f"{clean_slug(agent)}.md"
    if af.exists():
        persona = af.read_text()
    prompt = (
        f"{persona}\n\nThis is your memory of what you have done and been asked:\n{mem_txt}\n\n"
        f"Question: {q}\nAnswer in a few sentences, only from your memory. "
        f"If your memory doesn't cover it, say so plainly."
    )
    try:
        r = claude.reason(prompt)
        ans = (r.stdout or r.stderr or "").strip() or "(no answer)"
    except FileNotFoundError:
        ans = "claude CLI not found — install Claude Code to let the agent reason."
    except subprocess.TimeoutExpired:
        ans = "(the agent took too long)"
    with contextlib.suppress(Exception):
        memory.remember(agent, f"Q: {q} — A(reasoned): {ans[:300]}", {}, kind="qa")
    return {"agent": agent, "answer": ans, "used": len(rec.get("results", [])), "mode": "memory"}


def knowledge(space: str | None, topic: str | None, query: str = "", k: str = "50") -> dict[str, Any]:
    """No space: the whole tree. A space (and maybe a topic): its entries."""
    if not space:
        return memory.knowledge_tree(SYSTEM)
    return memory.recall(SYSTEM, query, k=int(k), space=space, topic=topic)


def search(
    query: str = "", k: str = "12", since: str | None = None, space: str | None = None, topic: str | None = None
) -> dict[str, Any]:
    return memory.recall(SYSTEM, query, k=int(k), since_days=float(since) if since else None, space=space, topic=topic)
