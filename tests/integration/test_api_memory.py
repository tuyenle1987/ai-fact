"""Agent memory and the system index: GET /api/ask, /api/knowledge and /api/search, and POST /api/reason."""

import json
import subprocess
import sys
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ai_fact import claude, memory
from tests.conftest import FAKE_CLAUDE, Sandbox, script
from tests.integration.api_client import page_client

INDEX = [  # (text, space, topic) of the system index
    ("deploys go through the release pipeline", "infra", "deploys"),
    ("rollbacks need a ticket", "infra", "deploys"),
    ("Airflow runs the nightly jobs", "infra", "jobs"),
    ("refunds over 50 need a lead", "support", ""),
]


@pytest.fixture
def api() -> Iterator[TestClient]:
    with page_client() as client:
        yield client


@pytest.fixture
def index() -> None:
    for text, space, topic in INDEX:
        memory.remember("__system__", text, {"source": "wiki", "space": space, "topic": topic}, kind="index")


def texts(res: dict[str, Any]) -> list[str]:
    return [r["text"] for r in res["results"]]


def asked(agent: str) -> list[str]:
    """What asking an agent added to its memory."""
    return [r["text"] for r in memory.recall(agent, "", k=50, kinds=["qa"])["results"]]


def sessions(sandbox: Sandbox, ids: dict[str, str]) -> None:
    """Each agent's session id, as the orchestrator keeps them."""
    f = sandbox.data / "runs" / "agent-sessions.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(ids))


# ---------- GET /api/ask ----------


def test_asking_an_agent_gives_its_memories_and_it_remembers_being_asked(api: TestClient) -> None:
    memory.remember("dev", "fixed the null check in the cart", {"key": "PROJ-1"}, kind="output")
    memory.remember("dev", "reviewed the payment retry", {}, kind="output")
    res = api.get("/api/ask?agent=dev&q=null check").json()
    assert (res["agent"], res["mode"], texts(res)) == ("dev", "recency/keyword", ["fixed the null check in the cart"])
    assert res["results"][0]["meta"] == {"key": "PROJ-1"}
    assert asked("dev") == ["Q: null check — A: fixed the null check in the cart"]


def test_what_asking_remembers_is_the_start_of_the_first_two_answers(api: TestClient) -> None:
    for text in ("a" * 200, "b" * 200, "c" * 200):
        memory.remember("dev", text, {}, kind="output")
    api.get("/api/ask?agent=dev")
    assert asked("dev") == [f"Q: recent — A: {'c' * 120}; {'b' * 120}"]  # newest first, 120 characters each


def test_with_no_question_the_page_asks_for_whats_recent(api: TestClient) -> None:
    assert api.get("/api/ask?agent=ops&since=7").json()["results"] == []
    api.get("/api/ask?agent=ops")
    assert asked("ops") == ["Q: recent — A: Q: recent 7d — A: (nothing yet)", "Q: recent 7d — A: (nothing yet)"]


def test_asking_no_agent_remembers_nothing(api: TestClient) -> None:
    assert api.get("/api/ask?q=anything").json() == {"mode": "recency/keyword", "agent": "", "results": []}
    assert asked("") == []


def test_k_is_how_many_a_blank_one_is_the_default_and_a_bad_one_the_old_500(api: TestClient) -> None:
    for i in range(10):
        memory.remember("dev", f"note {i}", {}, kind="output")
    assert len(api.get("/api/ask?agent=dev&k=3").json()["results"]) == 3
    assert len(api.get("/api/ask?agent=dev&k=").json()["results"]) == 6  # the page's blank values count as missing
    r = api.get("/api/ask?agent=dev&k=many")
    assert (r.status_code, r.json()) == (500, {"error": "invalid literal for int() with base 10: 'many'"})


# ---------- GET /api/knowledge and /api/search ----------


@pytest.mark.usefixtures("index")
def test_the_knowledge_tree_and_the_entries_of_a_space(api: TestClient) -> None:
    tree = api.get("/api/knowledge").json()
    assert tree["scope"] == "__system__"
    counts = {sp: (s["count"], {tp: t["count"] for tp, t in s["topics"].items()}) for sp, s in tree["spaces"].items()}
    assert counts == {"infra": (3, {"deploys": 2, "jobs": 1}), "support": (1, {"general": 1})}
    entries = api.get("/api/knowledge?space=infra&topic=deploys").json()
    assert texts(entries) == ["rollbacks need a ticket", "deploys go through the release pipeline"]  # newest first
    assert len(texts(api.get("/api/knowledge?space=infra&topic=").json())) == 3  # topic= blank: the whole space
    assert texts(api.get("/api/knowledge?space=infra&q=airflow").json()) == ["Airflow runs the nightly jobs"]


@pytest.mark.usefixtures("index")
def test_search_finds_index_entries_by_word_space_and_topic(api: TestClient) -> None:
    assert texts(api.get("/api/search?q=pipeline").json()) == ["deploys go through the release pipeline"]
    assert len(texts(api.get("/api/search?q=&k=2").json())) == 2
    assert texts(api.get("/api/search?space=support").json()) == ["refunds over 50 need a lead"]
    assert texts(api.get("/api/search?space=infra&topic=jobs&since=1").json()) == ["Airflow runs the nightly jobs"]
    assert len(texts(api.get("/api/search").json())) == 4  # k is 12 unless asked


# ---------- POST /api/reason ----------


def test_an_agent_reasons_from_its_persona_and_its_memory(api: TestClient, sandbox: Sandbox) -> None:
    (sandbox.home / ".claude" / "agents").mkdir(parents=True)
    (sandbox.home / ".claude" / "agents" / "dev.md").write_text("You are dev.")
    memory.remember("dev", "fixed the null check", {}, kind="output")
    r = api.post("/api/reason", json={"agent": " dev ", "q": " what about the null check? "})  # recalled by its words

    [call] = sandbox.claude_calls()
    prompt = call["argv"][-1]
    assert call["argv"] == ["-p", "--model", "opus", prompt]
    assert prompt.startswith("You are dev.\n\nThis is your memory of what you have done and been asked:\n- [")
    assert prompt.endswith(
        "] fixed the null check\n\nQuestion: what about the null check?\n"
        "Answer in a few sentences, only from your memory. If your memory doesn't cover it, say so plainly."
    )
    answer = f"fake reply (session ) to: {prompt[:60]}\ndone. LOOKS GOOD"
    assert (r.status_code, r.json()) == (200, {"agent": "dev", "answer": answer, "used": 1, "mode": "memory"})
    assert asked("dev") == [f"Q: what about the null check? — A(reasoned): {answer}"]


def test_an_agent_with_a_session_answers_from_a_copy_of_it(api: TestClient, sandbox: Sandbox) -> None:
    sessions(sandbox, {"dev": "s1"})
    memory.remember("dev", "fixed the null check", {}, kind="output")
    r = api.post("/api/reason", json={"agent": "dev", "q": "what are you on?"})

    [call] = sandbox.claude_calls()  # the copy answered: no call from memory
    prompt = call["argv"][-1]
    assert call["argv"] == [
        *["-p", "--model", "opus", "--restricted", "--strict-mcp-config", "--tools", ""],
        *["--resume", "s1", "--fork-session", "--no-session-persistence", prompt],
    ]
    assert prompt.startswith("This is a side question from the person watching you work.")
    assert prompt.endswith("\n\nQuestion: what are you on?")
    answer = f"fake reply (session s1) to: {prompt[:60]}\ndone. LOOKS GOOD"
    assert (r.status_code, r.json()) == (200, {"agent": "dev", "answer": answer, "used": 0, "mode": "session"})
    assert asked("dev") == [f"Q: what are you on? — A(reasoned): {answer}"]
    assert json.loads((sandbox.data / "runs" / "agent-sessions.json").read_text()) == {"dev": "s1"}


def test_when_the_copy_of_its_session_fails_the_agent_answers_from_memory(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions(sandbox, {"dev": "s1"})
    memory.remember("dev", "fixed the null check", {}, kind="output")
    fork_fails = f'case " $* " in *" --fork-session "*) export FAKE_CLAUDE_MODE=fail;; esac\nexec "{sys.executable}" "{FAKE_CLAUDE}" "$@"'
    monkeypatch.setenv("AI_FACT_CLAUDE", str(script(sandbox.bin / "claude-no-fork", fork_fails)))
    r = api.post("/api/reason", json={"agent": "dev", "q": "the null check?"})

    side, mem = (c["argv"] for c in sandbox.claude_calls())
    assert side[-5:-1] == ["--resume", "s1", "--fork-session", "--no-session-persistence"]
    assert mem == ["-p", "--model", "opus", mem[-1]]
    answer = f"fake reply (session ) to: {mem[-1][:60]}\ndone. LOOKS GOOD"
    assert (r.status_code, r.json()) == (200, {"agent": "dev", "answer": answer, "used": 1, "mode": "memory"})
    assert asked("dev") == [f"Q: the null check? — A(reasoned): {answer}"]


def test_the_page_gets_the_whole_answer_and_memory_keeps_its_first_300_characters(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AI_FACT_CLAUDE", str(script(sandbox.bin / "long-winded", f"echo {'z' * 400}")))
    assert api.post("/api/reason", json={"agent": "dev", "q": "why?"}).json()["answer"] == "z" * 400
    assert asked("dev") == [f"Q: why? — A(reasoned): {'z' * 300}"]


@pytest.mark.parametrize("body", [{}, {"agent": "dev"}, {"q": "why?"}, {"agent": "  ", "q": "why?"}, {"agent": None}])
def test_reasoning_needs_an_agent_and_a_question(api: TestClient, sandbox: Sandbox, body: dict[str, Any]) -> None:
    r = api.post("/api/reason", json=body)
    assert (r.status_code, r.json()) == (200, {"error": "agent and question required"})
    assert sandbox.claude_calls() == []


def test_when_claude_cannot_answer_the_agent_says_why(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    def answer() -> str:
        reply: str = api.post("/api/reason", json={"agent": "dev", "q": "why?"}).json()["answer"]
        return reply

    monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")
    assert answer() == "error: session gone"  # what claude printed on stderr
    monkeypatch.setenv("AI_FACT_CLAUDE", str(script(sandbox.bin / "silent", "exit 0")))
    assert answer() == "(no answer)"
    monkeypatch.setenv("AI_FACT_CLAUDE", str(sandbox.bin / "not-installed"))
    assert answer() == "claude CLI not found — install Claude Code to let the agent reason."

    def too_slow(prompt: str, timeout: float = 120) -> Any:
        raise subprocess.TimeoutExpired("claude", timeout)

    monkeypatch.setattr(claude, "reason", too_slow)
    assert answer() == "(the agent took too long)"
