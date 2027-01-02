"""Agent memory and the system index, as the page asks for them: recall, a reasoned answer and the agent's chat it
goes into, the knowledge tree, search.

Numbers arrive as the query string's text and are converted here, as the old handler did: a bad one raises.
"""

import contextlib
import hashlib
import subprocess
import threading
from pathlib import Path
from typing import Any

from ai_fact import board, claude, memory, orchestrator, paths
from ai_fact.services import chats
from ai_fact.services.names import clean_slug, page_slug

SYSTEM = "__system__"  # the system-wide index's scope in the memory table
HISTORY = 50  # messages of an agent's chat GET /api/chat returns
RECENT = 10  # messages of its chat that go with its next question
RECENT_MAX = 8000  # characters those may take
ASKING: dict[str, str] = {}  # each chat (key) with a question being answered, to that question: one at a time each
GUARD = threading.Lock()  # held to read or change ASKING and to add to a chat, so no read sees a question in both


class Busy(Exception):
    """The agent is still answering a question: the route answers 409."""


def ask(agent: str, query: str = "", k: str = "6", since: str | None = None) -> dict[str, Any]:
    """An agent's memories for the click-to-ask panel."""
    res = memory.recall(agent, query, k=int(k), since_days=float(since) if since else None)
    if agent:  # asking is itself remembered — the agent keeps the whole conversation
        label = query or (f"recent {since}d" if since else "recent")
        ans = "; ".join(r["text"][:120] for r in res.get("results", [])[:2]) or "(nothing yet)"
        with contextlib.suppress(Exception):
            memory.remember(agent, f"Q: {label} — A: {ans}", {}, kind="qa")
    return res


def _chat_key(agent: str) -> str:
    """An agent's chat file name: its slug, and when that is not the name itself, a '_' (no slug has one) and a hash
    of the name. Its memory and session go by the exact name too, so Dev and dev, or two names with no a-z or 0-9,
    never share a chat."""
    slug = clean_slug(agent)
    digest = hashlib.sha256(agent.encode(errors="surrogatepass")).hexdigest()
    return slug if slug == agent else f"{slug}_{digest[:12]}"


def chat(agent: str) -> dict[str, Any]:
    """An agent's chat in the chat box: its last HISTORY messages, oldest first, and the question it is answering
    now (asking, cleaned as the messages are; None when none). A blank agent has none."""
    agent = agent.strip()
    if not agent:
        return {"agent": agent, "history": [], "asking": None}
    key = _chat_key(agent)
    with GUARD:
        return {"agent": agent, "history": chats.read(paths.chat_log(key), HISTORY), "asking": ASKING.get(key)}


def clear(agent: str) -> dict[str, bool]:
    """Deletes an agent's chat and nothing else: its memory and its Claude Code session stay. Busy while it answers
    a question, whose answer would go into the chat after it. A blank agent is a ValueError (a 400)."""
    agent = agent.strip()
    if not agent:
        raise ValueError("agent required")
    key = _chat_key(agent)
    with GUARD:  # as reason() checks: a question is either being answered (Busy) or starts after, in the new chat
        if key in ASKING:
            raise Busy(f"{agent} is still answering the last question")
        paths.chat_log(key).unlink(missing_ok=True)
    return {"ok": True}


def reason(agent: str | None, q: str | None) -> dict[str, Any]:
    """Let an agent actually REASON about a question: a copy of its own session answers when it has one (mode
    "session"), else its persona + recalled memory go into `claude -p` (mode "memory"). Either way the question goes
    with its chat so far, and a real answer is added to that chat. Busy while the agent answers another question."""
    agent = (agent or "").strip()
    q = (q or "").strip()
    if not agent or not q:
        return {"error": "agent and question required"}
    key = _chat_key(agent)
    log = paths.chat_log(key)
    with GUARD:
        if key in ASKING:
            raise Busy(f"{agent} is still answering the last question")
        ASKING[key] = board.clean(q)
    said: list[tuple[str, str]] = []
    try:
        reply, said = _answer(agent, q, log)
        return reply
    finally:
        with GUARD:  # in one hold: no read sees the question both asked and in the chat
            del ASKING[key]
            if said:
                chats.append(log, said)


def _answer(agent: str, q: str, log: Path) -> tuple[dict[str, Any], list[tuple[str, str]]]:
    """The reply, and what goes into the chat: the question and a real answer, or nothing."""
    so_far = _recent(log)
    side = orchestrator.side_question(agent, q, so_far)
    if side is not None:
        with contextlib.suppress(Exception):
            memory.remember(agent, f"Q: {q} — A(reasoned): {side[:300]}", {}, kind="qa")
        return {"agent": agent, "answer": side, "used": 0, "mode": "session"}, [("you", q), (agent, side)]
    rec = memory.recall(agent, q, k=8)
    mem_txt = "\n".join(f"- [{r['at']}] {r['text']}" for r in rec.get("results", [])) or "(no memory yet)"
    persona = ""
    af = paths.agents_dir() / f"{page_slug(agent)}.md"
    if paths.exists(af):
        with contextlib.suppress(OSError):  # one it cannot read, such as a folder of that name, is no persona either
            persona = af.read_text()
    prompt = (
        f"{persona}\n\nThis is your memory of what you have done and been asked:\n{mem_txt}\n\n"
        f"{so_far}Question: {q}\nAnswer in a few sentences, only from your memory. "
        f"If your memory doesn't cover it, say so plainly."
    )
    real = False  # only a reply on exit 0 goes into the chat: what claude printed on a failure is shown, not kept
    try:
        r = claude.reason(prompt)
        ans = (r.stdout or r.stderr or "").strip() or "(no answer)"
        real = r.returncode == 0 and bool(r.stdout.strip())
    except FileNotFoundError:
        ans = "claude CLI not found — install Claude Code to let the agent reason."
    except subprocess.TimeoutExpired:
        ans = "(the agent took too long)"
    with contextlib.suppress(Exception):
        memory.remember(agent, f"Q: {q} — A(reasoned): {ans[:300]}", {}, kind="qa")
    reply = {"agent": agent, "answer": ans, "used": len(rec.get("results", [])), "mode": "memory"}
    return reply, ([("you", q), (agent, ans)] if real else [])


def _recent(log: Path) -> str:
    """The chat so far, to go before the next question: its last RECENT messages, the oldest dropped while they are
    over RECENT_MAX characters (the newest alone keeps its start). "" with no chat, so the prompt is as it was."""
    lines = [f"{'Person' if m['who'] == 'you' else 'You'}: {m['text']}" for m in chats.read(log, RECENT)]
    while len(lines) > 1 and len("\n".join(lines)) > RECENT_MAX:
        lines.pop(0)
    text = "\n".join(lines)[:RECENT_MAX]
    return f"Your chat with the person so far, oldest first:\n{text}\n\n" if text else ""


def knowledge(space: str | None, topic: str | None, query: str = "", k: str = "50") -> dict[str, Any]:
    """No space: the whole tree. A space (and maybe a topic): its entries."""
    if not space:
        return memory.knowledge_tree(SYSTEM)
    return memory.recall(SYSTEM, query, k=int(k), space=space, topic=topic)


def search(
    query: str = "", k: str = "12", since: str | None = None, space: str | None = None, topic: str | None = None
) -> dict[str, Any]:
    return memory.recall(SYSTEM, query, k=int(k), since_days=float(since) if since else None, space=space, topic=topic)
