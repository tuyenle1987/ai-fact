"""Agent memory and the system index: GET /api/ask, /api/knowledge and /api/search, POST /api/reason, and the
agent's chat it keeps, GET /api/chat, which DELETE /api/chat clears."""

import contextlib
import json
import re
import subprocess
import sys
import threading
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ai_fact import claude, memory, paths
from ai_fact.services import chats
from ai_fact.services import memory as service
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
    assert call["argv"] == [
        *["-p", "--model", "opus", "--restricted", "--strict-mcp-config", "--tools", ""],
        *["--no-session-persistence", prompt],
    ], "no tools, no MCP, and nothing of it saved as a session"
    assert prompt.startswith("You are dev.\n\nThis is your memory of what you have done and been asked:\n- [")
    assert prompt.endswith(
        "] fixed the null check\n\nQuestion: what about the null check?\n"
        "Answer in a few sentences, only from your memory. If your memory doesn't cover it, say so plainly."
    )
    answer = f"fake reply (session ) to: {prompt[:60]}\ndone. LOOKS GOOD"
    assert (r.status_code, r.json()) == (200, {"agent": "dev", "answer": answer, "used": 1, "mode": "memory"})
    assert asked("dev") == [f"Q: what about the null check? — A(reasoned): {answer}"]


def test_an_agent_whose_name_has_a_space_reasons_from_the_persona_the_page_installed(
    api: TestClient, sandbox: Sandbox
) -> None:
    paths.agents_dir().mkdir(parents=True)
    (paths.agents_dir() / "code-reviewer.md").write_text("You review code.")  # the page's slug() of the name
    r = api.post("/api/reason", json={"agent": "Code Reviewer", "q": "what did you review?"})

    [call] = sandbox.claude_calls()
    prompt = call["argv"][-1]
    assert prompt.startswith("You review code.\n\nThis is your memory of what you have done and been asked:\n")
    assert r.json()["mode"] == "memory"


@pytest.mark.parametrize("agent", ["a " * 127, "dev"], ids=["file-name-too-long", "a-folder-in-its-place"])
def test_an_agent_whose_persona_cannot_be_read_answers_from_its_memory_alone(
    api: TestClient, sandbox: Sandbox, agent: str
) -> None:
    paths.agents_dir().mkdir(parents=True)  # as `ai-fact setup` makes it
    (paths.agents_dir() / "dev.md").mkdir()  # a folder where dev's persona would be
    # "a " * 127 slugs to 253 characters: 256 bytes with .md, one more than a file name holds
    r = api.post("/api/reason", json={"agent": agent, "q": "hi"})
    assert r.status_code == 200, r.text

    [call] = sandbox.claude_calls()
    prompt = call["argv"][-1]
    assert prompt.startswith("\n\nThis is your memory of what you have done and been asked:\n"), "no persona"
    answer = f"fake reply (session ) to: {prompt[:60]}\ndone. LOOKS GOOD"
    assert r.json() == {"agent": agent.strip(), "answer": answer, "used": 0, "mode": "memory"}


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
    assert mem == [
        *["-p", "--model", "opus", "--restricted", "--strict-mcp-config", "--tools", ""],
        *["--no-session-persistence", mem[-1]],
    ]
    answer = f"fake reply (session ) to: {mem[-1][:60]}\ndone. LOOKS GOOD"
    assert (r.status_code, r.json()) == (200, {"agent": "dev", "answer": answer, "used": 1, "mode": "memory"})
    assert asked("dev") == [f"Q: the null check? — A(reasoned): {answer}"]


def test_the_page_gets_the_whole_answer_and_memory_keeps_its_first_300_characters(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AI_FACT_CLAUDE", str(script(sandbox.bin / "long-winded", f"echo {'z' * 400}")))
    assert api.post("/api/reason", json={"agent": "dev", "q": "why?"}).json()["answer"] == "z" * 400
    assert asked("dev") == [f"Q: why? — A(reasoned): {'z' * 300}"]
    assert chat(api, "dev") == [("you", "why?"), ("dev", "z" * 400)], "the chat keeps the whole answer"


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


# ---------- an agent's chat: what POST /api/reason asked and answered, as GET /api/chat returns it ----------


def chat(api: TestClient, agent: str) -> list[tuple[str, str]]:
    """Who said what in an agent's chat, oldest first."""
    return [(m["who"], m["text"]) for m in api.get("/api/chat", params={"agent": agent}).json()["history"]]


def chat_sent(sandbox: Sandbox) -> str | None:
    """The chat so far that went with the last question claude got; None when none did."""
    prompt = sandbox.claude_calls()[-1]["argv"][-1]
    m = re.search(r"Your chat with the person so far, oldest first:\n(.*)\n\nQuestion: ", prompt, re.S)
    return m[1] if m else None


def saved_chat(agent: str, texts: list[str]) -> None:
    """An agent's chat file holding these messages, the person's and the agent's in turn."""
    f = paths.chat_log(agent)
    f.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {"who": agent if i % 2 else "you", "text": t, "at": "2026-12-31T10:00:00+00:00"} for i, t in enumerate(texts)
    ]
    f.write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_each_answer_goes_into_the_agents_chat_after_its_question(api: TestClient, sandbox: Sandbox) -> None:
    one = api.post("/api/reason", json={"agent": " dev ", "q": "what did you fix?"}).json()["answer"]
    two = api.post("/api/reason", json={"agent": "dev", "q": "and the second one?"}).json()["answer"]
    r = api.get("/api/chat?agent=dev")
    assert (r.status_code, r.json()["agent"]) == (200, "dev")
    assert chat(api, "dev") == [
        ("you", "what did you fix?"),
        ("dev", one),
        ("you", "and the second one?"),
        ("dev", two),
    ]
    assert all(m["at"] for m in r.json()["history"])
    assert [p.relative_to(sandbox.data).as_posix() for p in sandbox.data.rglob("*.jsonl")] == ["logs/chats/dev.jsonl"]


def test_a_follow_up_goes_to_the_copy_of_its_session_with_the_chat_so_far(api: TestClient, sandbox: Sandbox) -> None:
    sessions(sandbox, {"dev": "s1"})
    one = api.post("/api/reason", json={"agent": "dev", "q": "what did you fix?"}).json()
    assert chat_sent(sandbox) is None, "no chat yet: the prompt is as it was"
    two = api.post("/api/reason", json={"agent": "dev", "q": "and the second one?"}).json()
    assert (one["mode"], two["mode"]) == ("session", "session")
    assert sandbox.claude_calls()[-1]["argv"][-1].endswith(
        "No tools are available here.\n\nYour chat with the person so far, oldest first:\n"
        f"Person: what did you fix?\nYou: {one['answer']}\n\nQuestion: and the second one?"
    )


def test_a_follow_up_answered_from_memory_goes_with_the_chat_so_far_too(api: TestClient, sandbox: Sandbox) -> None:
    one = api.post("/api/reason", json={"agent": "dev", "q": "what did you fix?"}).json()
    assert chat_sent(sandbox) is None, "no chat yet: the prompt is as it was"
    two = api.post("/api/reason", json={"agent": "dev", "q": "and the second one?"}).json()
    assert (one["mode"], two["mode"]) == ("memory", "memory")
    assert sandbox.claude_calls()[-1]["argv"][-1].endswith(
        f"\n\nYour chat with the person so far, oldest first:\nPerson: what did you fix?\nYou: {one['answer']}\n\n"
        "Question: and the second one?\nAnswer in a few sentences, only from your memory. "
        "If your memory doesn't cover it, say so plainly."
    )


def test_the_chat_sent_with_a_question_is_its_last_10_messages_in_at_most_8000_characters(
    api: TestClient, sandbox: Sandbox
) -> None:
    def line(i: int, text: str) -> str:
        return f"{'You' if i % 2 else 'Person'}: {text}"

    saved_chat("dev", [f"m{i}" for i in range(12)])
    api.post("/api/reason", json={"agent": "dev", "q": "next?"})
    assert chat_sent(sandbox) == "\n".join(line(i, f"m{i}") for i in range(2, 12))
    saved_chat("dev", [chr(97 + i) * 1000 for i in range(10)])  # ten lines of about 1,000 characters
    api.post("/api/reason", json={"agent": "dev", "q": "next?"})
    sent = chat_sent(sandbox) or ""
    assert sent == "\n".join(line(i, chr(97 + i) * 1000) for i in range(3, 10)), "the oldest are dropped first"
    assert len(sent) <= 8000
    saved_chat("dev", ["z" * 9000])
    api.post("/api/reason", json={"agent": "dev", "q": "next?"})
    assert chat_sent(sandbox) == ("Person: " + "z" * 9000)[:8000], "the newest alone keeps its start"


def test_only_a_real_answer_goes_into_the_chat(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    def answer() -> str:
        reply: str = api.post("/api/reason", json={"agent": "dev", "q": "why?"}).json()["answer"]
        return reply

    sessions(sandbox, {"dev": "s1"})  # each time its copy fails first, then its memory does
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")
    assert answer() == "error: session gone"  # shown as before
    monkeypatch.setenv("AI_FACT_CLAUDE", str(script(sandbox.bin / "silent", "exit 0")))
    assert answer() == "(no answer)"
    monkeypatch.setenv("AI_FACT_CLAUDE", str(script(sandbox.bin / "half", "echo half an answer; exit 1")))
    assert answer() == "half an answer"
    monkeypatch.setenv("AI_FACT_CLAUDE", str(sandbox.bin / "not-installed"))
    assert answer() == "claude CLI not found — install Claude Code to let the agent reason."

    def too_slow(prompt: str, timeout: float = 120) -> Any:
        raise subprocess.TimeoutExpired("claude", timeout)

    monkeypatch.setattr(claude, "reason", too_slow)
    assert answer() == "(the agent took too long)"
    assert chat(api, "dev") == []
    assert not paths.chat_log("dev").exists()


def test_each_agent_keeps_its_own_chat_and_one_named_advisor_never_mixes_with_the_advisors(
    api: TestClient, sandbox: Sandbox
) -> None:
    dev = api.post("/api/reason", json={"agent": "dev", "q": "and you?"}).json()["answer"]
    agent = api.post("/api/reason", json={"agent": "advisor", "q": "what are you on?"}).json()["answer"]
    setup = api.post("/api/advisor/chat", json={"q": "what next?"}).json()["answer"]
    assert chat(api, "dev") == [("you", "and you?"), ("dev", dev)]
    assert chat(api, "advisor") == [("you", "what are you on?"), ("advisor", agent)]
    assert [(m["who"], m["text"]) for m in api.get("/api/advisor").json()["history"]] == [
        ("you", "what next?"),
        ("advisor", setup),
    ]
    assert chat(api, "ops") == []
    api.post("/api/reason", json={"agent": "advisor", "q": "and then?"})
    assert chat_sent(sandbox) == f"Person: what are you on?\nYou: {agent}", "its own chat, not the setup chat"
    logs = sorted(p.relative_to(paths.logs_dir()).as_posix() for p in paths.logs_dir().rglob("*.jsonl"))
    assert logs == ["advisor.jsonl", "chats/advisor.jsonl", "chats/dev.jsonl"]


def test_agents_whose_names_clean_alike_keep_their_own_chats(api: TestClient, sandbox: Sandbox) -> None:
    for one, other in [("開発", "テスト"), ("Dev Ops", "devops"), ("QA_bot", "qabot")]:
        first = api.post("/api/reason", json={"agent": one, "q": "what did you find?"}).json()["answer"]
        second = api.post("/api/reason", json={"agent": other, "q": "and you?"}).json()["answer"]
        assert chat_sent(sandbox) is None, f"{other}'s question goes without {one}'s chat"
        assert chat(api, one) == [("you", "what did you find?"), (one, first)]
        assert chat(api, other) == [("you", "and you?"), (other, second)]
    assert chat(api, "研究员") == [], "nor does a name never asked read any of theirs"
    assert len(list((paths.logs_dir() / "chats").glob("*.jsonl"))) == 6


@pytest.mark.parametrize(
    "query", ["", "?agent=", "?agent=%20", "?agent=ghost"], ids=["none", "blank", "space", "unknown"]
)
def test_a_blank_or_unknown_agent_has_an_empty_chat(api: TestClient, query: str) -> None:
    saved_chat("item", ["hi", "hello"])  # agent item's chat: a blank name, which cleans to item, does not read it
    r = api.get("/api/chat" + query)
    assert (r.status_code, r.json()) == (
        200,
        {"agent": "ghost" if "ghost" in query else "", "history": [], "asking": None},
    )


def test_an_agents_chat_recovers_from_a_torn_line_and_returns_its_last_50(api: TestClient) -> None:
    f = paths.chat_log("dev")
    f.parent.mkdir(parents=True)
    rows = [{"who": "you", "text": f"q{i}\u0000", "at": "2026-12-31T10:00:00+00:00"} for i in range(60)]
    f.write_text("".join(json.dumps(r) + "\n" for r in rows) + "not json\n" + '{"who": "you", "te')
    answer = api.post("/api/reason", json={"agent": "dev", "q": "hi"}).json()["answer"]
    assert f.read_text().split("\n")[-4] == '{"who": "you", "te', (
        "the torn line ends with a newline, so it swallows nothing"
    )
    history = chat(api, "dev")
    assert len(history) == 50
    assert history[:2] == [("you", "q12\ufffd"), ("you", "q13\ufffd")], "a NUL shows as U+FFFD"
    assert history[-2:] == [("you", "hi"), ("dev", answer)]


def test_a_second_question_to_an_agent_still_answering_is_a_409_that_asks_nothing(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked, go = threading.Event(), threading.Event()
    real = claude.reason

    def held(prompt: str, timeout: float = 120) -> Any:
        if "\nQuestion: one\n" in prompt:  # the first question waits here until the test lets it go
            asked.set()
            go.wait(10)
        return real(prompt, timeout=timeout)

    monkeypatch.setattr(claude, "reason", held)
    first: list[Any] = []
    t = threading.Thread(target=lambda: first.append(api.post("/api/reason", json={"agent": "dev", "q": "one"})))
    t.start()
    try:
        assert asked.wait(10), "the first question is being answered"
        r = api.post("/api/reason", json={"agent": "dev", "q": "two"})
        assert (r.status_code, r.json()) == (409, {"error": "dev is still answering the last question"})
        assert "answer" in api.post("/api/reason", json={"agent": "Dev", "q": "three"}).json(), "others still answer"
    finally:
        go.set()
        t.join(timeout=20)
    assert first[0].status_code == 200
    assert chat(api, "dev") == [("you", "one"), ("dev", first[0].json()["answer"])]
    assert not [c for c in sandbox.claude_calls() if "Question: two" in c["argv"][-1]]
    assert "answer" in api.post("/api/reason", json={"agent": "dev", "q": "four"}).json(), "free once it answered"


# ---------- what an agent is asked now: GET /api/chat's asking, while POST /api/reason runs ----------


@contextlib.contextmanager
def answering(api: TestClient, monkeypatch: pytest.MonkeyPatch, body: str, reply: Any = None) -> Iterator[list[Any]]:
    """Posts the question in body and holds it in claude.reason until the block ends; the list yielded gets the
    response then. With a reply, claude.reason answers that instead of running the fake."""
    held, go = threading.Event(), threading.Event()
    real = claude.reason

    def hold(prompt: str, timeout: float = 120) -> Any:
        held.set()
        go.wait(10)
        return reply or real(prompt, timeout=timeout)

    monkeypatch.setattr(claude, "reason", hold)
    done: list[Any] = []
    t = threading.Thread(target=lambda: done.append(api.post("/api/reason", content=body)))
    t.start()
    try:
        assert held.wait(10), "the question is being answered"
        yield done
    finally:
        go.set()
        t.join(timeout=20)


def test_while_an_agent_answers_its_chat_names_the_question_and_then_holds_it_with_its_answer(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved_chat("dev", ["what did you fix?", "the null check"])
    so_far = [("you", "what did you fix?"), ("dev", "the null check")]
    with answering(api, monkeypatch, json.dumps({"agent": "dev", "q": " and the second one? "})) as done:
        r = api.get("/api/chat?agent=dev").json()
        assert (r["asking"], [(m["who"], m["text"]) for m in r["history"]]) == ("and the second one?", so_far)
        assert api.get("/api/chat?agent=ops").json()["asking"] is None, "only dev is asked"
    answer = done[0].json()["answer"]
    r = api.get("/api/chat?agent=dev").json()
    assert r["asking"] is None
    assert [(m["who"], m["text"]) for m in r["history"]] == [*so_far, ("you", "and the second one?"), ("dev", answer)]


def test_the_question_being_answered_reads_as_its_line_in_the_chat_will(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    answered = subprocess.CompletedProcess(["claude"], 0, "it is\n", "")
    with answering(api, monkeypatch, json.dumps({"agent": "dev", "q": "is it\u0000 fixed\ud800?"}), answered) as done:
        assert api.get("/api/chat?agent=dev").json()["asking"] == "is it\ufffd fixed\ufffd?", "cleaned, as lines are"
    assert done[0].status_code == 200
    assert chat(api, "dev") == [("you", "is it\ufffd fixed\ufffd?"), ("dev", "it is")]


def test_the_pair_goes_into_the_chat_under_the_lock_a_read_of_the_chat_waits_for(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    held: list[bool] = []
    real = chats.append

    def append(f: Any, messages: Any) -> None:
        held.append(service.GUARD.locked())
        real(f, messages)

    monkeypatch.setattr(chats, "append", append)
    assert "answer" in api.post("/api/reason", json={"agent": "dev", "q": "what did you fix?"}).json()
    assert held == [True], "the pair went in with the lock held, as asking ended"
    got: list[Any] = []
    with service.GUARD:
        t = threading.Thread(target=lambda: got.append(api.get("/api/chat?agent=dev")))
        t.start()
        t.join(0.3)
        assert t.is_alive(), "the read waits for the lock"
    t.join(10)
    assert [m["who"] for m in got[0].json()["history"]] == ["you", "dev"]


# ---------- clearing an agent's chat: DELETE /api/chat ----------


def test_clearing_an_agents_chat_deletes_that_chat_alone_and_keeps_its_memory_and_session(
    api: TestClient, sandbox: Sandbox
) -> None:
    for agent in ("Dev", "dev", "ops"):  # Dev's chat is not dev.jsonl: the name is not its own slug
        assert "answer" in api.post("/api/reason", json={"agent": agent, "q": "what did you fix?"}).json()
    sessions(sandbox, {"Dev": "5b7e3c52-6f0e-4d7a-9d43-0c5f1a2b3c4d"})
    kept = {agent: chat(api, agent) for agent in ("dev", "ops")}
    assert [len(c) for c in kept.values()] == [2, 2]
    remembered = asked("Dev")
    assert len(remembered) == 1, "the question it was asked"
    r = api.delete("/api/chat?agent=%20Dev%20")
    assert (r.status_code, r.json()) == (200, {"ok": True})
    assert chat(api, "Dev") == []
    assert {agent: chat(api, agent) for agent in ("dev", "ops")} == kept, "dev's and ops's chats stay"
    assert sorted(f.name for f in (paths.logs_dir() / "chats").iterdir()) == ["dev.jsonl", "ops.jsonl"]
    assert asked("Dev") == remembered, "its memory stays"
    sessions_file = sandbox.data / "runs" / "agent-sessions.json"
    assert json.loads(sessions_file.read_text()) == {"Dev": "5b7e3c52-6f0e-4d7a-9d43-0c5f1a2b3c4d"}, "its session stays"
    assert api.delete("/api/chat?agent=Dev").json() == {"ok": True}, "a chat already empty clears too"


def test_clearing_a_chat_while_its_agent_answers_is_a_409_that_deletes_nothing(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    so_far = ["what did you fix?", "the null check"]
    saved_chat("dev", so_far)
    with answering(api, monkeypatch, json.dumps({"agent": "dev", "q": "and the second one?"})) as done:
        r = api.delete("/api/chat?agent=dev")
        assert (r.status_code, r.json()) == (409, {"error": "dev is still answering the last question"})
        assert api.delete("/api/chat?agent=ops").json() == {"ok": True}, "another agent's clears"
    assert [text for _, text in chat(api, "dev")] == [*so_far, "and the second one?", done[0].json()["answer"]]


@pytest.mark.parametrize("query", ["", "?agent=", "?agent=%20"], ids=["none", "blank", "space"])
def test_clearing_needs_an_agent(api: TestClient, query: str) -> None:
    saved_chat("item", ["hi", "hello"])  # agent item's chat: a blank name, which cleans to item, does not clear it
    r = api.delete("/api/chat" + query)
    assert (r.status_code, r.json()) == (400, {"error": "agent required"})
    assert chat(api, "item") == [("you", "hi"), ("item", "hello")]
