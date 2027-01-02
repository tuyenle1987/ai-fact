"""orchestrator.py: a workflow run as a team. Each agent's session, its lock, the resume cursor, loops,
gates and human steps, and the team meeting. Agents answer in-process unless a test checks the claude call."""

import fcntl
import json
import re
import sqlite3
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from ai_fact import board, memory, orchestrator, paths
from ai_fact import playbooks as pb
from tests.conftest import Sandbox, script

Step = dict[str, Any]
DEV: Step = {"who": "a1", "name": "dev", "do": "fix it"}
REV: Step = {"who": "a2", "name": "rev", "do": "review it"}
OPS: Step = {"who": "a1", "name": "ops", "do": "ship it"}
HUMAN: Step = {"who": "human", "name": "human", "do": "merge the PR"}
KILLED = "(killed)"  # a scripted reply that stops the run at that step, as a kill or the page's Stop does
LOOP_LINE = (
    "This step is part of a review loop. The loop ends when a step's very last line is exactly LOOKS GOOD, after "
    "its one-line summary: write that line only when your step is a review that found nothing that must change.\n"
    "Do it, then end with a one-line summary for the next agent."
)


@dataclass
class Agents:
    """orchestrator.ask in-process: each agent gives its next scripted reply, and its last one again after that."""

    replies: dict[str, list[str]] = field(default_factory=dict)
    asked: list[tuple[str, str, bool]] = field(default_factory=list)  # agent, prompt, meeting turn?

    def __call__(self, step: Step, prompt: str, meeting: bool = False) -> str:
        name = step.get("name") or "agent"
        said = self.replies.get(name, [f"{name} did it"])
        reply = said.pop(0) if len(said) > 1 else said[0]
        if reply == KILLED:
            raise KeyboardInterrupt
        self.asked.append((name, prompt, meeting))
        return reply

    def steps(self) -> list[str]:
        return [a for a, _, meeting in self.asked if not meeting]

    def prompts(self, agent: str) -> list[str]:
        return [p for a, p, meeting in self.asked if a == agent and not meeting]

    def meeting_turns(self) -> list[str]:
        return [p for _, p, meeting in self.asked if meeting]


@pytest.fixture
def agents(monkeypatch: pytest.MonkeyPatch) -> Agents:
    a = Agents()
    monkeypatch.setattr(orchestrator, "ask", a)
    return a


@pytest.fixture
def notes(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """What the note-taker was handed, instead of asking claude for playbook changes."""
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(pb, "meeting_notes", lambda *a, **kw: calls.append((*a, kw)) or ([], []))
    return calls


def run(slug: str, key: str = "PROJ-1") -> Any:
    """One `ai-fact orchestrate <slug> [key]` in this process: its exit code."""
    with pytest.raises(SystemExit) as e:
        orchestrator.main([slug, *([key] if key else [])])
    return e.value.code


def sessions(sandbox: Sandbox) -> Path:
    f = sandbox.data / "runs" / "agent-sessions.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    return f


def lines(f: Path) -> list[dict[str, Any]]:
    return [json.loads(ln) for ln in f.read_text().splitlines()]


# ---------- one agent's claude session ----------


@pytest.fixture
def echo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "echo")  # the fake prints its arguments, one per line


def argv_of(step: Step) -> list[str]:
    return orchestrator._claude(step, "hi", "sid", True)[1].splitlines()


@pytest.mark.usefixtures("echo")
def test_an_agents_model_and_effort_reach_its_claude_session() -> None:
    assert argv_of({"model": "claude-opus-4-6", "effort": "max"})[1:5] == [
        "--model",
        "claude-opus-4-6",
        "--effort",
        "max",
    ]


@pytest.mark.usefixtures("echo")
def test_a_model_with_no_effort_setting_gets_no_effort_flag() -> None:
    assert "--effort" not in argv_of({"model": "claude-haiku-4-5", "effort": ""})


@pytest.mark.usefixtures("echo")
def test_an_old_run_spec_with_no_effort_keeps_medium() -> None:
    assert argv_of({})[1:5] == ["--model", "opus", "--effort", "medium"], "an old run-spec with no effort keeps medium"


@pytest.mark.parametrize(
    ("version", "snapshot"),
    [("2.1.267 (Claude Code)", ["--system-prompt-snapshot", "off"]), ("2.1.266 (Claude Code)", [])],
    ids=["new", "old"],
)
def test_an_agents_persona_goes_on_every_turn_of_its_session_as_the_file_is_now(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, version: str, snapshot: list[str]
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_VERSION", version)
    monkeypatch.setenv("FAKE_CLAUDE_OPTIONS", json.dumps({"--system-prompt-snapshot": "2.1.267"}))  # older: refused
    persona = sandbox.home / ".claude" / "agents" / "dev.md"
    persona.parent.mkdir(parents=True)
    persona.write_text("You are dev, a careful developer.")
    step = {
        "name": "dev",
        "agentFile": "~/.claude/agents/dev.md",
        "model": "sonnet",
        "tools": ["Bash(ai-fact memory *)"],
    }
    assert orchestrator.ask(step, "fix it").startswith("fake reply")
    sid = json.loads(sessions(sandbox).read_text())["dev"]
    persona.write_text("You are dev. Edited on the page.")
    assert orchestrator.ask(step, "next").startswith("fake reply")
    assert orchestrator.ask(step, "what did this run teach you?", meeting=True).startswith("fake reply")
    asked, made, resumed, forked = [c["argv"] for c in sandbox.claude_calls()]
    assert asked == ["--version"], "asked once for this process's turns"
    assert made == [
        *["-p", "--model", "sonnet", "--effort", "medium", "--restricted", "--tools", "Bash"],
        *["--permission-mode", "dontAsk", "--allowedTools", "Bash(ai-fact memory *)"],
        *["--session-id", sid, "--append-system-prompt", "You are dev, a careful developer.", *snapshot, "fix it"],
    ]
    edited = ["--append-system-prompt", "You are dev. Edited on the page.", *snapshot]
    assert resumed[resumed.index("--resume") :] == ["--resume", sid, *edited, "next"]
    fork = ["--resume", sid, "--fork-session", "--no-session-persistence", *edited, "what did this run teach you?"]
    assert forked[forked.index("--resume") :] == fork


@pytest.mark.usefixtures("echo")
def test_a_missing_or_unreadable_persona_file_is_no_persona(sandbox: Sandbox) -> None:
    assert "--append-system-prompt" not in argv_of({"agentFile": "~/.claude/agents/gone.md"})
    (sandbox.home / ".claude" / "agents" / "folder.md").mkdir(parents=True)
    assert "--append-system-prompt" not in argv_of({"agentFile": "~/.claude/agents/folder.md"})


def test_a_failed_resume_starts_the_agent_a_fresh_session(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    body = 'case " $* " in *" --resume "*) echo "no such session" >&2; exit 1;; esac\necho "fresh start"'
    monkeypatch.setenv("AI_FACT_CLAUDE", str(script(sandbox.bin / "claude-forgot", body)))
    sessions(sandbox).write_text('{"dev": "old", "rev": "r1"}')
    assert orchestrator.ask({"name": "dev"}, "go on") == "fresh start"
    m = json.loads(sessions(sandbox).read_text())
    assert m["rev"] == "r1"
    assert m["dev"] != "old"
    assert re.fullmatch(r"[0-9a-f-]{36}", m["dev"])


@pytest.mark.parametrize(
    ("error", "reply"),
    [
        (FileNotFoundError(), "NEEDS YOU: claude CLI not found"),
        (subprocess.TimeoutExpired("claude", 5), "NEEDS YOU: step timed out"),
    ],
)
def test_a_step_that_cannot_reach_claude_is_a_gate(
    error: Exception, reply: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    got: dict[str, Any] = {}

    def turn(**kw: Any) -> tuple[int, str]:
        got.update(kw)
        raise error

    monkeypatch.setattr(orchestrator.claude, "agent_turn", turn)
    assert orchestrator.ask({"name": "dev", "timeout": 5}, "go") == reply
    assert got["timeout"] == 5, "the step's own timeout"


def test_an_empty_reply_reads_no_output(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(orchestrator.claude, "agent_turn", lambda **kw: (0, ""))
    assert orchestrator.ask({"name": "dev"}, "go") == "(no output)"


def test_a_meeting_turn_talks_to_a_fork_that_is_never_saved(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    sessions(sandbox).write_text('{"dev": "s1"}')
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "echo")
    argv = orchestrator.ask({"name": "dev"}, "hi", meeting=True).splitlines()
    assert argv[argv.index("--resume") + 1] == "s1", argv
    assert {"--fork-session", "--no-session-persistence"} <= set(argv), argv
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")  # "error: session gone" on stderr, exit 1
    assert orchestrator.ask({"name": "dev"}, "hi", meeting=True) == "", "a failed meeting turn said its error"
    assert json.loads(sessions(sandbox).read_text()) == {"dev": "s1"}, "a meeting turn changed the agent's session"


def test_a_meeting_turn_needs_a_session_and_a_claude(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    assert orchestrator.ask({"name": "dev"}, "hi", meeting=True) == ""
    assert sandbox.claude_calls() == []
    assert not sessions(sandbox).exists(), "no session is made for a meeting"
    sessions(sandbox).write_text('{"dev": "s1"}')
    monkeypatch.setenv("AI_FACT_CLAUDE", str(sandbox.home / "no-claude"))
    assert orchestrator.ask({"name": "dev"}, "hi", meeting=True) == ""

    def slow(**kw: Any) -> tuple[int, str]:
        raise subprocess.TimeoutExpired("claude", 1)

    monkeypatch.setattr(orchestrator.claude, "agent_turn", slow)
    assert orchestrator.ask({"name": "dev"}, "hi", meeting=True) == ""


# ---------- a side question from the page, like Claude Code's /btw ----------


def test_a_side_question_goes_to_a_copy_of_the_agents_session_with_no_tools(sandbox: Sandbox) -> None:
    sessions(sandbox).write_text('{"dev": "s1", "rev": "r1"}')
    answer = orchestrator.side_question("dev", "what are you on?")
    [call] = sandbox.claude_calls()
    prompt = call["argv"][-1]
    assert call["argv"] == [
        *["-p", "--model", "opus", "--restricted", "--strict-mcp-config", "--tools", ""],
        *["--resume", "s1", "--fork-session", "--no-session-persistence", prompt],
    ]
    assert prompt == (
        "This is a side question from the person watching you work. You are a copy of your session, and the real one "
        "may still be working: a command that shows no result yet is still running there, not lost. Answer briefly "
        "from what you already know, including any task you are in the middle of. Do not continue the task. "
        "No tools are available here.\n\n"
        "Question: what are you on?"
    )
    assert answer == f"fake reply (session s1) to: {prompt[:60]}\ndone. LOOKS GOOD"


def test_a_side_question_leaves_the_agents_session_as_it_was(sandbox: Sandbox) -> None:
    orchestrator.ask({"name": "dev"}, "fix the cart")  # its first step makes its session, and the fake saves it
    saved = sandbox.data / ".fake-claude" / "sessions"

    def now() -> tuple[bytes, dict[str, str]]:
        return sessions(sandbox).read_bytes(), {f.name: f.read_text() for f in saved.iterdir()}

    before = now()
    assert list(before[1]) == [json.loads(before[0])["dev"] + ".jsonl"]
    assert orchestrator.side_question("dev", "what are you on?")
    assert now() == before, "a side question changed the agent's session id or saved to a session"


def test_a_side_question_does_not_wait_for_the_step_the_agent_is_running(sandbox: Sandbox) -> None:
    sessions(sandbox).write_text('{"dev": "s1"}')
    got: list[str | None] = []
    with orchestrator.agent_free("dev", "w", "PROJ-9", 1):  # a task's step has the agent
        th = threading.Thread(target=lambda: got.append(orchestrator.side_question("dev", "what are you on?")))
        th.start()
        th.join(10)
        assert got, "the side question waited for the agent's lock"
    assert (got[0] or "").startswith("fake reply (session s1)")


def test_a_side_question_with_no_session_or_no_answer_is_none(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert orchestrator.side_question("dev", "what now?") is None
    assert sandbox.claude_calls() == []
    assert not sessions(sandbox).exists(), "a side question made the agent a session"
    sessions(sandbox).write_text('{"dev": "s1"}')
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")  # "error: session gone" on stderr, exit 1
    assert orchestrator.side_question("dev", "what now?") is None
    monkeypatch.setenv("AI_FACT_CLAUDE", str(script(sandbox.bin / "silent", "exit 0")))
    assert orchestrator.side_question("dev", "what now?") is None, "an empty reply is no answer"
    monkeypatch.setenv("AI_FACT_CLAUDE", str(sandbox.home / "no-claude"))
    assert orchestrator.side_question("dev", "what now?") is None

    def slow(prompt: str, *, session_id: str, timeout: float = 120) -> tuple[int, str]:
        raise subprocess.TimeoutExpired("claude", timeout)

    monkeypatch.setattr(orchestrator.claude, "side_question", slow)
    assert orchestrator.side_question("dev", "what now?") is None
    assert json.loads(sessions(sandbox).read_text()) == {"dev": "s1"}


def test_a_broken_session_map_reads_as_empty(sandbox: Sandbox) -> None:
    sessions(sandbox).write_text("{half")
    assert orchestrator._sessions() == {}


def test_a_session_map_that_cannot_be_written_never_stops_a_step(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions(sandbox).write_text('{"rev": "r1"}')

    def full(*a: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(orchestrator.os, "replace", full)
    orchestrator._set_session("dev", "s1")
    assert json.loads(sessions(sandbox).read_text()) == {"rev": "r1"}


# ---------- one step at a time per agent ----------


def waiting_line(sandbox: Sandbox) -> None:
    f, deadline = sandbox.data / "runs" / "progress.jsonl", time.monotonic() + 5
    while time.monotonic() < deadline:
        if f.exists() and any(json.loads(ln)["status"] == "waiting" for ln in f.read_text().splitlines()):
            return
        time.sleep(0.01)
    pytest.fail("the second task never said it was waiting")


def test_an_agent_does_one_step_at_a_time(sandbox: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    entered: list[int] = []

    def second_task() -> None:
        with orchestrator.agent_free("dev", "w", "PROJ-1", 1):
            entered.append(1)

    with orchestrator.agent_free("dev", "w", "PROJ-9", 1):
        th = threading.Thread(target=second_task)
        th.start()
        waiting_line(sandbox)  # it reports "waiting" just before it blocks: no fixed sleep to outrun
        assert not entered, "a second task got the agent while the first one had it"
    th.join(3)
    out = capsys.readouterr().out
    assert entered
    assert "(waiting: dev is busy on PROJ-9)" in out, out
    assert any(
        json.loads(ln)["status"] == "waiting"
        for ln in (sandbox.data / "runs" / "progress.jsonl").read_text().splitlines()
    )


def test_the_lock_names_who_holds_the_agent(sandbox: Sandbox) -> None:
    with orchestrator.agent_free("dev", "w", "PROJ-9", 1):
        assert (sandbox.data / "runs" / "locks" / "dev.lock").read_text() == "PROJ-9"
    with orchestrator.agent_free("Dev Ops/2", "w", "", 1):
        assert (sandbox.data / "runs" / "locks" / "Dev_Ops_2.lock").read_text() == "w", "no ticket: the workflow"


def test_the_session_map_is_written_under_its_lock(sandbox: Sandbox) -> None:
    f = sessions(sandbox)
    f.write_text('{"x": "1"}')
    with open(f.with_suffix(".lock"), "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)  # another task is writing the map
        th = threading.Thread(target=orchestrator._set_session, args=("y", "2"))
        th.start()
        time.sleep(0.3)
        assert json.loads(f.read_text()) == {"x": "1"}, "the map was written without its lock"
    th.join(3)
    assert json.loads(f.read_text()) == {"x": "1", "y": "2"}, "an agent's session id was lost"


# ---------- a run: steps, the cursor, loops and gates ----------


def test_the_command_needs_a_slug_and_steps(sandbox: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as e:
        orchestrator.main([])
    assert (e.value.code, capsys.readouterr().out) == (2, "usage: ai-fact orchestrate <slug> [KEY]\n")
    sandbox.spec("flat", {"kind": "workflow", "prompt": "do it all"})
    assert run("flat") == 2
    assert capsys.readouterr().out == "no structured plan in run-spec; use `ai-fact run` for this one\n"


@pytest.mark.usefixtures("notes")
def test_each_agent_gets_its_step_what_came_before_and_the_approved_rules(
    sandbox: Sandbox, agents: Agents, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pb, "team_rules", lambda wf: ["- read the log first"] if wf == "fix" else [])
    agents.replies["dev"] = ["fixed the null check"]
    sandbox.spec("fix", {"steps": [DEV, REV]})
    assert run("fix") == 0
    [dev], [rev] = agents.prompts("dev"), agents.prompts("rev")
    assert dev.startswith("You are dev. Ticket: PROJ-1.\n\n")
    assert "a person approved each one):\n- read the log first\n\n" in dev
    assert "- read the log first" in rev
    assert "Context handed to you so far:\n(you are first)\n\nYour step: fix it\n" in dev
    assert "Context handed to you so far:\n[dev] fixed the null check\n\nYour step: review it\n" in rev
    assert dev.endswith("STOP and reply starting with 'NEEDS YOU:'.")


@pytest.mark.usefixtures("notes")
def test_rules_that_cannot_be_read_do_not_stop_the_run(
    sandbox: Sandbox, agents: Agents, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(wf: str) -> list[str]:
        raise OSError("proposals.json is gone")

    monkeypatch.setattr(pb, "team_rules", broken)
    sandbox.spec("fix", {"steps": [DEV]})
    assert run("fix", "") == 0
    assert "Rules your team learned" not in agents.prompts("dev")[0]
    assert agents.prompts("dev")[0].startswith("You are dev. Ticket: (none).")


# ---------- the playbook library in a step's prompt ----------

KEYS: Step = {"who": "a1", "name": "dev", "do": "rotate the signing keys"}
LIBRARY = "Playbooks in your library that may fit this step, best first:\n"
SEARCH = "After you read the ticket, search the library in your own words: ai-fact playbooks search <words>\n"


def read_line(slug: str, key: str, n: int) -> str:
    return f"If one fits, read it before you start: ai-fact playbooks read {slug} {key} {n} <slug>\n"


def skill(slug: str, description: str) -> None:
    f = paths.skills_dir() / slug / "SKILL.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f"---\nname: {slug}\ndescription: {description}\n---\n")


def allowed(argv: list[str]) -> list[str]:
    """The allow rules of one claude call: the values after --allowedTools, up to the next flag."""
    i = argv.index("--allowedTools") + 1
    return argv[i : next(j for j in range(i, len(argv)) if argv[j].startswith("--"))]


def lets(rule: str, command: str) -> bool:
    """Whether a command starts with what a Bash(<words> *) rule names, then a space."""
    m = re.fullmatch(r"Bash\((.+) \*\)", rule)
    assert m, rule
    return command.startswith(m.group(1) + " ")


@pytest.mark.usefixtures("notes")
def test_a_step_may_search_the_library_and_read_a_playbook_as_its_own_task_when_it_holds_another_playbook(
    sandbox: Sandbox,
) -> None:
    skill("rotate-signing-keys", "rotates the signing keys with no downtime")
    sandbox.spec("keys", {"steps": [KEYS, REV]})
    assert run("keys") == 0
    dev, rev = [
        c["argv"] for c in sandbox.claude_calls() if c["argv"] != ["--version"] and "--fork-session" not in c["argv"]
    ]
    assert f"{LIBRARY}- rotate-signing-keys (rotate-signing-keys): " in dev[-1], "the prompt, claude's last argument"
    assert allowed(dev) == [
        "Bash(ai-fact board post keys PROJ-1 1 *)",
        "Bash(ai-fact playbooks search *)",
        "Bash(ai-fact playbooks read keys PROJ-1 1 *)",
    ]
    assert f"{SEARCH}{read_line('keys', 'PROJ-1', 1)}" in dev[-1]
    assert LIBRARY not in rev[-1], "nothing in the library fits reviewing"
    assert allowed(rev) == [
        "Bash(ai-fact board post keys PROJ-1 2 *)",
        "Bash(ai-fact playbooks search *)",
        "Bash(ai-fact playbooks read keys PROJ-1 2 *)",
    ], "its words may find one after it reads the ticket"
    assert f"Your step: review it\n{SEARCH}{read_line('keys', 'PROJ-1', 2)}To tell the next" in rev[-1]


@pytest.mark.parametrize("do", ["", "  "])
@pytest.mark.usefixtures("notes")
def test_a_step_with_no_text_gets_no_playbook_list(sandbox: Sandbox, do: str) -> None:
    skill("a-first", "the first playbook by name")
    sandbox.spec("keys", {"steps": [{**KEYS, "do": do}]})
    assert run("keys") == 0
    [dev] = [
        c["argv"] for c in sandbox.claude_calls() if c["argv"] != ["--version"] and "--fork-session" not in c["argv"]
    ]
    assert LIBRARY not in dev[-1], "a blank query lists the first playbooks by name, which fit nothing"
    assert SEARCH in dev[-1], "it may still search once it reads the ticket"


@pytest.mark.parametrize("held", [[], ["keys"]])
@pytest.mark.usefixtures("notes")
def test_a_library_with_no_playbook_but_the_workflows_own_gives_no_search_and_no_read(
    sandbox: Sandbox, held: list[str]
) -> None:
    for slug in held:
        skill(slug, "rotate the signing keys: this workflow's own steps")
    sandbox.spec("keys", {"steps": [KEYS]})
    assert run("keys") == 0
    [dev] = [
        c["argv"] for c in sandbox.claude_calls() if c["argv"] != ["--version"] and "--fork-session" not in c["argv"]
    ]
    assert allowed(dev) == ["Bash(ai-fact board post keys PROJ-1 1 *)"]
    assert "playbooks search" not in dev[-1]
    assert "playbooks read" not in dev[-1]


@pytest.mark.usefixtures("notes")
def test_a_steps_read_rule_lets_it_read_as_its_own_task_and_never_as_another(
    sandbox: Sandbox, agents: Agents, capsys: pytest.CaptureFixture[str]
) -> None:
    skill("rotate-signing-keys", "rotates the signing keys with no downtime")
    sandbox.spec("keys", {"steps": [KEYS, REV]})
    assert run("keys", "PROJ-1 *) Bash(rm") == 0  # a key that tries to widen its rule
    [dev] = agents.prompts("dev")
    [command] = re.findall(r"^If one fits, read it before you start: (.+) <slug>$", dev, re.M)
    assert command == "ai-fact playbooks read keys PROJ-1Bashrm 1"
    rule = f"Bash({command} *)"
    assert lets(rule, f"{command} rotate-signing-keys")
    for other in (
        "ai-fact playbooks read keys PROJ-2 1 rotate-signing-keys",
        "ai-fact playbooks read keys PROJ-1Bashrm 2 rotate-signing-keys",
        "ai-fact playbooks read keys PROJ-1Bashrm 12 rotate-signing-keys",
        "ai-fact playbooks read keys2 PROJ-1Bashrm 1 rotate-signing-keys",
        "ai-fact playbooks read keys - 1 rotate-signing-keys",
        "ai-fact playbooks read rotate-signing-keys",
        "ai-fact board post keys PROJ-1Bashrm 1 x",
    ):
        assert not lets(rule, other), other
    capsys.readouterr()  # what the run printed
    pb.main([*command.split()[2:], "rotate-signing-keys"])  # what the agent's exact command runs
    assert capsys.readouterr().out == (paths.skills_dir() / "rotate-signing-keys" / "SKILL.md").read_text()
    [line] = [json.loads(ln) for ln in (paths.logs_dir() / "playbook-reads.jsonl").read_text().splitlines()]
    assert (line["factory"], line["key"], line["step"], line["who"]) == ("keys", "PROJ-1Bashrm", 1, "dev")


@pytest.mark.usefixtures("notes")
def test_the_slug_a_steps_prompt_names_reads_that_playbook_with_the_command_the_prompt_gives(
    sandbox: Sandbox, agents: Agents, capsys: pytest.CaptureFixture[str]
) -> None:
    skill("Pdf_Tools", "fills and merges pdf forms")
    skill("pdftools", "another playbook")
    sandbox.spec("forms", {"steps": [{"who": "a1", "name": "dev", "do": "fill the pdf form"}]})
    assert run("forms") == 0
    [prompt] = agents.prompts("dev")
    [slug] = re.findall(r"^- Pdf_Tools \((.+)\): fills and merges pdf forms$", prompt, re.M)
    capsys.readouterr()  # what the run printed
    pb.main(["read", "forms", "PROJ-1", "1", slug])
    assert capsys.readouterr().out == (paths.skills_dir() / "Pdf_Tools" / "SKILL.md").read_text()


@pytest.mark.usefixtures("notes")
def test_a_steps_prompt_names_the_5_library_playbooks_that_fit_it_best_but_not_its_own_workflows(
    sandbox: Sandbox, agents: Agents
) -> None:
    skill("keys", "rotate the signing keys: this workflow's own steps")
    long = "rotates the signing keys with no downtime. " + "x" * 300
    skill("rotate-signing-keys", long)
    for i in range(6):
        skill(f"audit-{i}", f"checks which signing keys are older than {i} years")
    skill("cron-fix", "moves a cron job to Airflow")
    sandbox.spec("keys", {"steps": [KEYS]})
    assert run("keys") == 0
    [prompt] = agents.prompts("dev")
    block = prompt.split("Your step: rotate the signing keys\n", 1)[1]
    assert block.startswith(LIBRARY)
    lines = block[len(LIBRARY) :].split(SEARCH, 1)[0].splitlines()
    assert lines[0] == f"- rotate-signing-keys (rotate-signing-keys): {long[:150]}"
    assert len(lines) == 5
    assert all(
        re.fullmatch(r"- (audit-\d) \(\1\): checks which signing keys are older than \d years", ln) for ln in lines[1:]
    )
    assert "(keys)" not in prompt
    assert "cron-fix" not in prompt
    assert "Skill tool" not in prompt, "a step's agent runs with Bash only"


@pytest.mark.usefixtures("notes")
def test_a_step_no_library_playbook_fits_gets_no_list_but_may_still_search(sandbox: Sandbox, agents: Agents) -> None:
    skill("fix-nulls", "fix a null check")
    sandbox.spec("fix", {"steps": [DEV, REV]})
    assert run("fix") == 0
    [dev], [rev] = agents.prompts("dev"), agents.prompts("rev")
    listed = f"{LIBRARY}- fix-nulls (fix-nulls): fix a null check\n"
    assert f"Your step: fix it\n{listed}{SEARCH}{read_line('fix', 'PROJ-1', 1)}To tell the next" in dev
    assert f"Your step: review it\n{SEARCH}{read_line('fix', 'PROJ-1', 2)}To tell the next" in rev
    assert "Playbooks in your library" not in rev


@pytest.mark.usefixtures("notes")
def test_a_library_that_breaks_never_stops_a_step(
    sandbox: Sandbox, agents: Agents, monkeypatch: pytest.MonkeyPatch
) -> None:
    tried: list[str] = []

    def broken(q: str, n: int, exclude: Any = ()) -> list[dict[str, str]]:
        tried.append(q)
        raise sqlite3.DatabaseError("file is not a database")

    monkeypatch.setattr(orchestrator.library, "search", broken)
    sandbox.spec("fix", {"steps": [DEV]})
    assert run("fix") == 0
    assert tried == ["fix it"]
    [dev] = agents.prompts("dev")
    assert "Your step: fix it\n" in dev
    assert "Playbooks in your library" not in dev
    assert "ai-fact playbooks" not in dev, "a search or a read there would fail as well"


@pytest.mark.usefixtures("notes")
def test_a_run_reports_each_step_logs_its_end_and_remembers_the_work(sandbox: Sandbox, agents: Agents) -> None:
    agents.replies["dev"] = ["fixed the null check"]
    sandbox.spec("fix", {"steps": [DEV, REV]})
    assert run("fix") == 0
    steps = [(r["step"], r["who"], r["status"]) for r in lines(sandbox.data / "runs" / "progress.jsonl")]
    assert [s for s in steps if s[2] != "meeting"] == [
        (1, "dev", "running"),
        (2, "rev", "running"),
        (2, "done", "done"),
    ]
    [end] = lines(sandbox.data / "runs.jsonl")
    assert end.pop("at")
    assert end == {"slug": "fix", "key": "PROJ-1", "status": "done", "kind": "workflow"}
    texts = [(r["kind"], r["text"]) for r in memory.recall("dev", k=10)["results"]]
    assert ("output", "fixed the null check") in texts
    assert ("input", "[fix PROJ-1] step 1: fix it") in texts


@pytest.mark.usefixtures("notes")
def test_a_human_step_stops_the_run_and_a_rerun_picks_up_after_it(
    sandbox: Sandbox, agents: Agents, capsys: pytest.CaptureFixture[str]
) -> None:
    agents.replies["dev"] = ["fixed the null check"]
    sandbox.spec("ship", {"steps": [DEV, HUMAN, REV]})
    state = sandbox.data / "runs" / "ship__PROJ-1.state.json"
    assert run("ship") == 1
    assert "NEEDS YOU at step 2: merge the PR  (do it, then re-run: ai-fact run ship PROJ-1)" in capsys.readouterr().out
    assert json.loads(state.read_text())["i"] == 2
    assert lines(sandbox.data / "runs.jsonl")[-1]["status"] == "needs-you"
    assert run("ship") == 0
    out = capsys.readouterr().out
    assert "(resuming ship PROJ-1 at step 3)" in out
    assert "=== step 3 [rev] ===" in out
    assert "=== step 1" not in out
    assert agents.steps() == ["dev", "rev"]
    assert "[dev] fixed the null check" in agents.prompts("rev")[0], "the cursor keeps what the steps before said"
    assert not state.exists()


@pytest.mark.usefixtures("notes")
def test_a_cursor_whose_slug_now_holds_another_workflow_is_not_resumed(
    sandbox: Sandbox, agents: Agents, capsys: pytest.CaptureFixture[str]
) -> None:
    """Another workflow making the same slug was installed while this task waited for a person: resuming would run
    its steps from this task's cursor. The run stops with the cursor kept, and goes on once its own is back."""
    sandbox.spec("ship", {"id": "f1", "steps": [DEV, HUMAN, REV]})
    state = sandbox.data / "runs" / "ship__PROJ-1.state.json"
    assert run("ship") == 1
    cursor = state.read_text()
    assert json.loads(cursor)["id"] == "f1"
    sandbox.spec("ship", {"id": "f9", "steps": [dict(REV, do="something else"), HUMAN, DEV]})
    capsys.readouterr()
    assert run("ship") == 1
    assert capsys.readouterr().out == (
        "NOT RESUMED: ship holds another workflow's steps now. Run PROJ-1 from the page, which installs its own "
        "workflow again, to continue it.\n"
    )
    assert agents.steps() == ["dev"]
    assert state.read_text() == cursor
    sandbox.spec("ship", {"id": "f1", "steps": [DEV, HUMAN, REV]})
    assert run("ship") == 0
    assert agents.steps() == ["dev", "rev"]
    assert not state.exists()


@pytest.mark.usefixtures("notes")
@pytest.mark.parametrize(
    ("cursor_has", "spec_has"),
    [({}, {"id": "f1"}), ({"id": None}, {"id": "f1"}), ({"id": "f1"}, {})],
    ids=["a-cursor-from-before-ids", "a-cursor-an-install-with-no-id-wrote", "an-install-with-no-id"],
)
def test_a_cursor_or_install_with_no_id_cannot_tell_so_the_run_goes_on(
    sandbox: Sandbox,
    agents: Agents,
    capsys: pytest.CaptureFixture[str],
    cursor_has: dict[str, Any],
    spec_has: dict[str, Any],
) -> None:
    """After an upgrade: an older page sent no id. Only two ids that differ say another workflow holds the slug."""
    sandbox.spec("ship", {"steps": [DEV, HUMAN, REV]})
    state = sandbox.data / "runs" / "ship__PROJ-1.state.json"
    assert run("ship") == 1
    state.write_text(json.dumps({k: v for k, v in json.loads(state.read_text()).items() if k != "id"} | cursor_has))
    sandbox.spec("ship", spec_has | {"steps": [DEV, HUMAN, REV]})
    capsys.readouterr()
    assert run("ship") == 0
    assert "(resuming ship PROJ-1 at step 3)" in capsys.readouterr().out
    assert agents.steps() == ["dev", "rev"]
    assert not state.exists()


@pytest.mark.usefixtures("notes")
def test_a_broken_cursor_starts_the_run_over(
    sandbox: Sandbox, agents: Agents, capsys: pytest.CaptureFixture[str]
) -> None:
    sandbox.spec("fix", {"steps": [DEV, REV]})
    (sandbox.data / "runs" / "fix__PROJ-1.state.json").write_text("{half")
    assert run("fix") == 0
    assert agents.steps() == ["dev", "rev"]
    assert "(resuming" not in capsys.readouterr().out
    assert not (sandbox.data / "runs" / "fix__PROJ-1.state.json").exists()


def test_a_needs_you_reply_is_a_gate_and_needs_your_review_is_not(
    sandbox: Sandbox, agents: Agents, notes: list[tuple[Any, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    agents.replies["dev"] = ["done, it needs your review"]
    agents.replies["rev"] = ["I need a person here. Needs you: a prod write"]
    sandbox.spec("fix", {"steps": [DEV, REV, dict(DEV, do="deploy")]})
    assert run("fix") == 1
    assert agents.steps() == ["dev", "rev"]
    assert agents.meeting_turns() == []
    assert notes == []
    assert "stopped: rev raised a gate." in capsys.readouterr().out
    assert lines(sandbox.data / "runs.jsonl")[-1]["status"] == "needs-you"
    progress = [(r["step"], r["who"], r["status"]) for r in lines(sandbox.data / "runs" / "progress.jsonl")]
    assert progress[-2:] == [(2, "rev", "needs-you"), (3, "done", "needs-you")]
    state = sandbox.data / "runs" / "fix__PROJ-1.state.json"
    assert json.loads(state.read_text())["i"] == 1, "the re-run does the gate's step again"
    agents.replies["rev"] = ["the person approved it: written"]
    assert run("fix") == 0
    assert "(resuming fix PROJ-1 at step 2)" in capsys.readouterr().out
    assert agents.steps() == ["dev", "rev", "rev", "dev"]
    assert not state.exists()


def killed(slug: str, key: str = "PROJ-1") -> dict[str, Any]:
    """One run of slug that a scripted reply kills mid-step: the cursor it left."""
    with pytest.raises(KeyboardInterrupt):
        orchestrator.main([slug, key])
    cursor: dict[str, Any] = json.loads(paths.run_state(slug, key).read_text())
    return cursor


@pytest.mark.usefixtures("notes")
def test_a_run_killed_during_step_3_of_4_resumes_at_step_3(
    sandbox: Sandbox, agents: Agents, capsys: pytest.CaptureFixture[str]
) -> None:
    agents.replies["ops"] = [KILLED, "shipped"]
    sandbox.spec("fix", {"steps": [DEV, REV, OPS, dict(REV, name="qa", do="check prod")]})
    cursor = killed("fix")
    assert (cursor["i"], cursor["hist"]) == (2, [[1, "dev", "dev did it"], [2, "rev", "rev did it"]])
    capsys.readouterr()
    assert run("fix") == 0
    assert "(resuming fix PROJ-1 at step 3)" in capsys.readouterr().out
    assert agents.steps() == ["dev", "rev", "ops", "qa"]
    assert "[rev] rev did it" in agents.prompts("ops")[0]
    assert not paths.run_state("fix", "PROJ-1").exists(), "a task that ends deletes its cursor"


@pytest.mark.usefixtures("notes")
def test_a_loop_that_goes_back_saves_its_first_step_and_the_rounds_so_far(
    sandbox: Sandbox, agents: Agents, capsys: pytest.CaptureFixture[str]
) -> None:
    agents.replies |= {"dev": ["dev 1", KILLED, "dev 2"], "rev": ["one more fix"]}
    sandbox.spec("fix", {"steps": [DEV, REV, OPS], "loop": {"from": 1, "to": 2, "max": 5}})
    cursor = killed("fix")
    assert (cursor["i"], cursor["rounds"]) == (0, 1)
    agents.replies["rev"] = ["Checked it.\nLOOKS GOOD"]
    capsys.readouterr()
    assert run("fix") == 0
    out = capsys.readouterr().out
    assert "(resuming fix PROJ-1 at step 1)" in out
    assert "(loop round 2: clean at step 2, on to step 3)" in out, "the count went on from the cursor"
    assert agents.steps() == ["dev", "rev", "dev", "rev", "ops"]


@pytest.mark.usefixtures("notes")
def test_a_clean_review_saves_the_step_after_the_loop(sandbox: Sandbox, agents: Agents) -> None:
    agents.replies |= {"rev": ["LOOKS GOOD"], "ops": [KILLED, "shipped"]}
    sandbox.spec("fix", {"steps": [DEV, REV, dict(REV, name="docs"), OPS], "loop": {"from": 1, "to": 3, "max": 3}})
    assert killed("fix")["i"] == 3, "step 4"
    assert run("fix") == 0
    assert agents.steps() == ["dev", "rev", "ops"]


@pytest.mark.usefixtures("notes")
def test_a_run_killed_right_after_it_resumes_keeps_its_cursor(
    sandbox: Sandbox, agents: Agents, capsys: pytest.CaptureFixture[str]
) -> None:
    sandbox.spec("ship", {"steps": [DEV, HUMAN, REV]})
    assert run("ship") == 1
    state = paths.run_state("ship", "PROJ-1")
    cursor = state.read_text()
    agents.replies["rev"] = [KILLED, "checked the deploy"]
    killed("ship")
    assert state.read_text() == cursor, "the cursor it resumed from"
    capsys.readouterr()
    assert run("ship") == 0
    assert "(resuming ship PROJ-1 at step 3)" in capsys.readouterr().out
    assert agents.steps() == ["dev", "rev"]
    assert not state.exists()


def test_a_cursor_that_cannot_be_written_whole_leaves_no_temp_file(
    sandbox: Sandbox, agents: Agents, notes: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.spec("fix", {"steps": [DEV, REV]})
    real = orchestrator.os.replace

    def refuse(src: Any, dst: Any) -> None:
        if str(dst).endswith(".state.json"):
            raise OSError(28, "No space left on device")
        real(src, dst)

    monkeypatch.setattr(orchestrator.os, "replace", refuse)
    assert run("fix") == 0, "a cursor it cannot save never stops the run"
    assert agents.steps() == ["dev", "rev"]
    assert [f.name for f in (sandbox.data / "runs").iterdir() if "state" in f.name] == []


@pytest.mark.usefixtures("notes")
def test_a_review_loop_goes_back_until_it_looks_good(
    sandbox: Sandbox, agents: Agents, capsys: pytest.CaptureFixture[str]
) -> None:
    agents.replies["rev"] = ["one more fix", "Checked the fix.\nlooks good"]  # any case
    sandbox.spec("fix", {"steps": [DEV, REV, OPS], "loop": {"from": 1, "to": 2, "max": 5}})
    assert run("fix") == 0
    assert agents.steps() == ["dev", "rev", "dev", "rev", "ops"]
    out = capsys.readouterr().out
    assert out.count("(loop round 1: not clean yet, back to step 1)") == 1
    assert out.count("(loop round 2: clean at step 2, on to step 3)") == 1
    assert "[rev] one more fix" in agents.prompts("dev")[1], "the second round hears the review"
    done = [r["rounds"] for r in lines(sandbox.data / "runs" / "progress.jsonl") if r["who"] == "done"]
    assert done == [2], "two rounds"


@pytest.mark.parametrize(
    "review",
    [
        'The rule: end with "LOOKS GOOD" when it is clean.\nIt is not: the null check is missing.',
        "LOOKS GOOD\nexcept the test, which must change",
        "Checked it.\nnot LOOKS GOOD",
        "done. LOOKS GOOD",
    ],
    ids=["quoted", "not-last", "not", "same-line"],
)
@pytest.mark.usefixtures("notes")
def test_a_looks_good_that_is_not_the_last_line_on_its_own_does_not_end_the_loop(
    sandbox: Sandbox, agents: Agents, review: str
) -> None:
    agents.replies["rev"] = [review]
    sandbox.spec("fix", {"steps": [DEV, REV, OPS], "loop": {"from": 1, "to": 2, "max": 3}})
    assert run("fix") == 0
    assert agents.steps() == ["dev", "rev"] * 3 + ["ops"]


@pytest.mark.usefixtures("notes")
def test_a_clean_review_ends_its_round_and_the_rest_of_the_round_does_not_run(
    sandbox: Sandbox, agents: Agents, capsys: pytest.CaptureFixture[str]
) -> None:
    agents.replies["rev"] = ["Checked the diff.\n\n**LOOKS GOOD**\n\n"]
    docs = dict(REV, name="docs", do="review the docs")
    sandbox.spec("fix", {"steps": [DEV, REV, docs, OPS], "loop": {"from": 1, "to": 3, "max": 3}})
    assert run("fix") == 0
    assert agents.steps() == ["dev", "rev", "ops"]
    assert "(loop round 1: clean at step 2, on to step 4)" in capsys.readouterr().out


@pytest.mark.usefixtures("notes")
def test_a_clean_reply_at_the_loops_first_step_skips_its_last(
    sandbox: Sandbox, agents: Agents, capsys: pytest.CaptureFixture[str]
) -> None:
    agents.replies["dev"] = ["Nothing to fix here.\n> Looks good."]
    sandbox.spec("fix", {"steps": [DEV, REV, OPS], "loop": {"from": 1, "to": 2, "max": 3}})
    assert run("fix") == 0
    assert agents.steps() == ["dev", "ops"]
    assert "(loop round 1: clean at step 1, on to step 3)" in capsys.readouterr().out


@pytest.mark.usefixtures("notes")
def test_a_looks_good_from_a_step_outside_the_loop_neither_skips_it_nor_goes_back(
    sandbox: Sandbox, agents: Agents, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only a step from loop.from to loop.to ends a round: a clean reply before the loop must not skip it, and one
    after it must not send the task back to loop.to + 1, which is that same step."""
    agents.replies |= {"dev": ["Fixed it.\nLOOKS GOOD"], "ops": ["Shipped it.\nLOOKS GOOD", "NEEDS YOU: ops ran twice"]}
    docs = dict(REV, name="docs", do="review the docs")
    sandbox.spec("fix", {"steps": [DEV, REV, docs, OPS], "loop": {"from": 2, "to": 3, "max": 1}})
    assert run("fix") == 0
    assert agents.steps() == ["dev", "rev", "docs", "ops"]
    assert "clean at step" not in capsys.readouterr().out
    done = [r["rounds"] for r in lines(sandbox.data / "runs" / "progress.jsonl") if r["who"] == "done"]
    assert done == [1], "one round, not clean, at the cap"


@pytest.mark.usefixtures("notes")
def test_only_a_step_inside_the_loop_is_told_how_the_loop_ends(sandbox: Sandbox, agents: Agents) -> None:
    sandbox.spec("fix", {"steps": [DEV, REV, OPS], "loop": {"from": 1, "to": 2, "max": 1}})
    assert run("fix") == 0
    [dev], [rev], [ops] = agents.prompts("dev"), agents.prompts("rev"), agents.prompts("ops")
    assert LOOP_LINE in dev
    assert LOOP_LINE in rev
    assert "review loop" not in ops
    sandbox.spec("flat", {"steps": [DEV]})
    assert run("flat") == 0
    assert "review loop" not in agents.prompts("dev")[-1], "no loop"


@pytest.mark.parametrize(
    ("reply", "clean"),
    [
        *[("LOOKS GOOD", True), ("looks good", True), ("**LOOKS GOOD**", True), ("`Looks Good`", True)],
        *[("> LOOKS GOOD.", True), ("# looks good!", True), ("Checked.\n\n  LOOKS GOOD  \n\n", True)],
        *[("_LOOKS GOOD_ .", True), ("NOT LOOKS GOOD", False), ("Looks good except the test", False)],
        *[("LOOKS GOOD\nbut fix the test", False), ("LOOKS GOOD..", False), ("LOOKS GOOD!!", False)],
        *[("", False), ("\n \n", False), ("LOOKS  GOOD", False), ("done. LOOKS GOOD", False)],
    ],
)
def test_a_reply_is_clean_only_when_its_last_line_is_looks_good(reply: str, clean: bool) -> None:
    assert orchestrator._looks_good(reply) is clean


@pytest.mark.parametrize(
    ("loop", "rounds"),
    [({"from": 1, "to": 2, "max": 2}, 2), ({"from": "1", "to": "2"}, 3), ({"from": 1, "to": 2, "max": "lots"}, 3)],
)
@pytest.mark.usefixtures("notes")
def test_a_review_loop_stops_at_its_cap(sandbox: Sandbox, agents: Agents, loop: dict[str, Any], rounds: int) -> None:
    sandbox.spec("fix", {"steps": [DEV, REV], "loop": loop})
    assert run("fix") == 0
    assert agents.steps() == ["dev", "rev"] * rounds


# ---------- the team meeting ----------

HIST = [(1, "dev", "x" * 400 + " so: fixed it"), (2, "rev", "LOOKS GOOD")]


def test_a_run_with_no_agents_has_no_meeting(
    agents: Agents, notes: list[tuple[Any, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    orchestrator.meeting([HUMAN], "w", "PROJ-1", [])
    assert (agents.asked, notes, capsys.readouterr().out) == ([], [], "")


def test_each_agent_speaks_once_then_answers_everyone(agents: Agents, notes: list[tuple[Any, ...]]) -> None:
    for k, who, out in HIST:
        board.post("w", "PROJ-1", who, out, step=k, kind="step")
    agents.replies |= {"dev": ["check the logs first"], "rev": ["y" * 2000]}
    lost = [board.entry("rev", "the reply the board lost", step=3, kind="step")]
    shown = board.prompt_text("w", "PROJ-1", lost)  # before the meeting posts its outcome
    assert shown == "[dev] " + "x" * 400 + " so: fixed it\n[rev] LOOKS GOOD\n[rev] the reply the board lost"
    orchestrator.meeting([DEV, HUMAN, REV, dict(DEV, do="again")], "w", "PROJ-1", HIST, lost=lost)
    turns = agents.meeting_turns()
    assert [t.split(":", 1)[0] for t in turns] == ["Team meeting"] * 2 + ["Team meeting, second round"] * 2
    assert "its agents (dev, rev) meet in the square" in turns[0]
    assert f"(each step's reply and what the team posted):\n{shown}\n\nThis task's numbers:\n" in turns[0]
    [(wf, key, said, run_said, kw)] = notes
    ran = "step 1 [dev]: " + "x" * 287 + " so: fixed it\nstep 2 [rev]: LOOKS GOOD"  # the last 300 characters of each
    assert (wf, key, run_said) == ("w", "PROJ-1", ran), "the note-taker hears each step's end"
    assert kw["board_text"] == shown, "and the board the agents heard"
    assert [w for w, _ in said] == ["dev", "rev", "dev", "rev"]
    assert said[1][1] == "y" * 1500, "what each says is capped"
    assert said[3][1] == "(answering everyone) " + "y" * 500, "what each says is capped"


def test_one_agent_has_no_second_round(agents: Agents, notes: list[tuple[Any, ...]]) -> None:
    orchestrator.meeting([DEV, dict(DEV, do="again")], "w", "PROJ-1", HIST)
    assert len(agents.meeting_turns()) == 1
    assert [w for w, _ in notes[0][2]] == ["dev"]


@pytest.mark.parametrize(
    "quiet", ["nothing new", "- Nothing new.", "**nothing new**", "'Nothing new'", "• nothing new here"]
)
def test_when_nobody_learned_anything_there_are_no_changes(
    quiet: str, agents: Agents, notes: list[tuple[Any, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    agents.replies |= {"dev": [quiet], "rev": [quiet]}
    orchestrator.meeting([DEV, REV], "w", "PROJ-1", HIST)
    assert len(agents.meeting_turns()) == 2, "no second round"
    assert notes == [], "no note-taker"
    assert "(nothing new: no playbook changes)" in capsys.readouterr().out


@pytest.mark.parametrize("said", ["there is nothing new", "new rule: read the log"])
def test_only_a_reply_that_starts_with_nothing_new_is_quiet(said: str) -> None:
    assert not orchestrator._quiet(said)


def test_a_turn_that_failed_says_nothing(agents: Agents, notes: list[tuple[Any, ...]]) -> None:
    agents.replies |= {"dev": [""], "rev": ["read the log first"]}
    orchestrator.meeting([DEV, REV], "w", "PROJ-1", HIST)
    assert [w for w, _ in notes[0][2]] == ["rev", "rev"]


def test_a_note_taker_that_fails_does_not_fail_the_meeting(
    agents: Agents, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fails(*a: Any, **kw: Any) -> tuple[list[dict[str, Any]], list[str]]:
        raise RuntimeError("claude exited with code 1 and no answer")

    monkeypatch.setattr(pb, "meeting_notes", fails)
    orchestrator.meeting([DEV], "w", "PROJ-1", HIST)
    assert "(the note-taker stopped: claude exited with code 1 and no answer)" in capsys.readouterr().out


def test_a_meeting_that_breaks_does_not_fail_the_run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def breaks(*a: Any) -> None:
        raise KeyError("name")

    monkeypatch.setattr(orchestrator, "meeting", breaks)
    orchestrator.hold_meeting([DEV], "w", "PROJ-1", HIST)
    assert capsys.readouterr().out == "(the team meeting stopped: 'name')\n"


def test_the_square_shows_who_spoke_last(sandbox: Sandbox, agents: Agents, notes: list[tuple[Any, ...]]) -> None:
    agents.replies |= {"dev": ["dev learned a"], "rev": ["rev learned b"]}
    orchestrator.meeting([DEV, REV], "w", "PROJ-1", HIST)
    rows = [r for r in lines(sandbox.data / "runs" / "progress.jsonl") if r["status"] == "meeting"]
    assert [(r["who"], r.get("by"), r.get("said")) for r in rows] == [
        ("dev", None, None),
        ("rev", "dev", "dev learned a"),
        ("dev", "rev", "rev learned b"),
        ("rev", "dev", "(answering everyone) dev learned a"),
        ("note-taker", "rev", "(answering everyone) rev learned b"),
    ]
    assert all(r["step"] == 3 for r in rows), "the meeting is the step after the last one"
