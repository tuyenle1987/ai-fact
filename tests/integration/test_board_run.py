"""A task's board in a run: each step gets the board and the one command that posts to it as its own step, the
orchestrator posts each step's reply, and a person's post reaches the next agent. A finished task saves its
numbers once; the meeting hears the board as a step reads it, and the numbers. Agents answer in-process; the
note-taker is the fake claude."""

import contextlib
import datetime
import json
import shlex
import sqlite3
from dataclasses import dataclass, field
from typing import Any

import pytest

from ai_fact import board, memory, orchestrator, paths, taskstats
from tests.conftest import Sandbox
from tests.fakes.fake_claude import NOTE_TAKER
from tests.integration.api_client import page_client

Step = dict[str, Any]
DEV: Step = {"who": "a1", "name": "dev", "do": "fix", "tools": ["Bash(ai-fact memory *)"]}
REV: Step = {"who": "a2", "name": "rev", "do": "review"}
HUM: Step = {"who": "human", "name": "human", "do": "merge"}


@dataclass
class Team:
    """orchestrator.ask in-process: an agent's step gets replies[name] (else "<name> did it"), a meeting turn gets
    `says`. Keeps every step's step (with its tools) and prompt, and every meeting turn's prompt."""

    replies: dict[str, str] = field(default_factory=dict)
    says: str = "read the log first"
    steps: list[tuple[Step, str]] = field(default_factory=list)
    meetings: list[str] = field(default_factory=list)

    def __call__(self, step: Step, prompt: str, meeting: bool = False) -> str:
        if meeting:
            self.meetings.append(prompt)
            return self.says
        self.steps.append((step, prompt))
        return self.replies.get(step["name"], f"{step['name']} did it")

    def prompt(self, name: str) -> str:
        """The prompt of that agent's last step."""
        return [p for s, p in self.steps if s["name"] == name][-1]


@pytest.fixture
def team(monkeypatch: pytest.MonkeyPatch) -> Team:
    t = Team()
    monkeypatch.setattr(orchestrator, "ask", t)
    return t


def run(slug: str = "w", key: str = "PROJ-8") -> Any:
    """One `ai-fact orchestrate <slug> <key>` in this process: its exit code."""
    with pytest.raises(SystemExit) as e:
        orchestrator.main([slug, key])
    return e.value.code


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime.datetime]:
    """The orchestrator's clock, which the test moves: each reading is one second after the last."""
    t = [datetime.datetime(2026, 12, 1, 10, 0, tzinfo=datetime.UTC)]

    def tick() -> str:
        t[0] += datetime.timedelta(seconds=1)
        return t[0].isoformat(timespec="seconds")

    monkeypatch.setattr(orchestrator, "now", tick)
    return t


def saved(key: str = "PROJ-8") -> list[tuple[str, float, str]]:
    """The task_stats rows of w <key>: name, value, started."""
    with contextlib.closing(sqlite3.connect(paths.db_file())) as c:
        return c.execute("SELECT name, value, started FROM task_stats WHERE slug = 'w' AND key = ?", (key,)).fetchall()


# ---------- steps hand over the board ----------


def test_the_next_step_sees_a_long_reply_whole(sandbox: Sandbox, team: Team) -> None:
    sandbox.spec("w", {"steps": [DEV, REV]})
    team.replies["dev"] = "x" * 10000 + " so: fixed it"
    assert run() == 0
    assert "\n[dev] " + "x" * 10000 + " so: fixed it\n" in team.prompt("rev")


LINUX_ARG_MAX = 131072  # bytes in one argument, its closing NUL included (MAX_ARG_STRLEN); claude gets the prompt so


def test_a_board_in_another_script_still_fits_in_one_argument(sandbox: Sandbox, team: Team) -> None:
    sandbox.spec("w", {"steps": [DEV, REV]})
    for n in range(20):  # 2,800 characters each, 3 bytes apiece in UTF-8: 56,000 characters, 168,000 bytes
        board.post("w", "PROJ-8", "person", f"{n:02d} " + "表" * 2797, kind="person")
    assert run() == 0
    prompt = team.prompt("rev")
    assert len(prompt.encode()) < LINUX_ARG_MAX, "Linux refuses the whole command with E2BIG"
    assert "\n[person] 19 表" in prompt, "the newest posts still come first"


def test_a_reply_holding_a_nul_reaches_the_board_the_memory_and_later_prompts_cleaned(
    sandbox: Sandbox, team: Team
) -> None:
    sandbox.spec("w", {"steps": [DEV, REV]})
    team.replies["dev"] = "fixed\x00it"  # an argument ends at a NUL: subprocess refuses it
    assert run() == 0
    assert run() == 0, "a later run of the ticket"
    prompts = [p for _, p in team.steps] + team.meetings
    assert len(prompts) == 2 * (2 + 4), "two steps and four meeting turns a run"
    assert [p for p in prompts if "\x00" in p] == [], "its board, its memory or the meeting's step record"
    assert "\n[dev] fixed\ufffdit\n" in team.prompt("rev")
    assert [p["text"] for p in board.read("w", "PROJ-8") if p["who"] == "dev"] == ["fixed\ufffdit"] * 2
    assert all("\x00" not in r["text"] for r in memory.recall("dev", "", k=50)["results"])


def test_a_hand_made_line_no_argument_can_carry_does_not_break_a_run(sandbox: Sandbox) -> None:
    """Every step and meeting turn a real (fake) claude process, so subprocess checks each argument."""
    sandbox.spec("w", {"steps": [DEV, REV]})
    f = paths.board_file("w", "PROJ-8")
    f.parent.mkdir(parents=True)
    line = {"at": "2026-12-01T10:00:00Z", "who": "person", "step": None, "kind": "person"}
    f.write_text(json.dumps(line | {"text": "merged\x00 \ud83d as #12"}) + "\n")  # as a hand edit or an old copy
    assert run() == 0
    assert run() == 0, "a later run of the ticket"
    agent_turns = [c for c in sandbox.claude_calls() if c["argv"] != ["--version"] and "--json-schema" not in c["argv"]]
    assert len(agent_turns) == 2 * (2 + 4), "two steps and four meeting turns a run"
    assert "[person] merged\ufffd \ufffd as #12" in agent_turns[0]["argv"][-1]


def test_each_steps_reply_is_on_the_board_with_its_step_number(sandbox: Sandbox, team: Team) -> None:
    sandbox.spec("w", {"steps": [DEV, REV]})
    assert run() == 0
    steps = [p for p in board.read("w", "PROJ-8") if p["kind"] != "meeting"]
    assert [(p["kind"], p["step"], p["who"], p["text"]) for p in steps] == [
        ("step", 1, "dev", "dev did it"),
        ("step", 2, "rev", "rev did it"),
    ]


def test_an_agent_may_post_only_to_its_own_tasks_board_as_its_own_step(sandbox: Sandbox, team: Team) -> None:
    sandbox.spec("w", {"steps": [DEV, REV], "loop": {"from": 1, "to": 2, "max": 2}})
    assert run() == 0
    tools = [(s["name"], s.get("tools")) for s, _ in team.steps]
    one_round = [
        ("dev", ["Bash(ai-fact memory *)", "Bash(ai-fact board post w PROJ-8 1 *)"]),
        ("rev", ["Bash(ai-fact board post w PROJ-8 2 *)"]),
    ]
    assert tools == one_round * 2, "one rule per step, its own; a loop round does not pile them up"


def test_the_prompt_gives_the_exact_post_command(sandbox: Sandbox, team: Team) -> None:
    sandbox.spec("w", {"steps": [DEV, REV]})
    assert run() == 0
    assert 'post it to the task\'s board: ai-fact board post w PROJ-8 2 "<text>"\n' in team.prompt("rev")
    assert run(key="") == 0
    assert 'ai-fact board post w - 1 "<text>"' in team.prompt("dev"), "no ticket"
    assert [p["who"] for p in board.read("w") if p["kind"] == "step"] == ["dev", "rev"]


@pytest.mark.parametrize(
    ("key", "named"), [("PROJ-1 *) Bash(rm", "PROJ-1Bashrm"), ("-", "-"), ("***", "-"), ("", "-")]
)  # Review Focus 3: the rule and the command the agent really gets, not board.allow_rule alone
def test_an_agents_command_posts_onto_its_own_tasks_board_whatever_the_key(
    sandbox: Sandbox, team: Team, key: str, named: str
) -> None:
    sandbox.spec("w", {"steps": [DEV, REV]})
    assert run(key=key) == 0
    (dev, prompt), (rev, _) = team.steps
    assert dev["tools"] == ["Bash(ai-fact memory *)", f"Bash(ai-fact board post w {named} 1 *)"]
    assert rev["tools"] == [f"Bash(ai-fact board post w {named} 2 *)"]
    command = f"ai-fact board post w {named} 1"
    assert f'board: {command} "<text>"\n' in prompt
    board.main([*shlex.split(command)[2:], "found", "it"])  # what the agent's exact command runs
    assert [p["text"] for p in board.read("w", key) if p["kind"] == "post"] == ["found it"], "not the board it reads"


def test_a_key_with_no_letter_or_digit_is_the_no_ticket_task_in_every_file(sandbox: Sandbox, team: Team) -> None:
    sandbox.spec("w", {"steps": [DEV, HUM, REV]})
    assert run(key="--") == 1, "stopped at the human step"
    lines = [json.loads(ln) for ln in paths.progress_file().read_text().splitlines()]
    assert {r["key"] for r in lines} == {""}, "the lines its numbers come from"
    assert run(key="") == 0, "the no-ticket task picks up after the human step: the same task"
    assert [s["name"] for s, _ in team.steps] == ["dev", "rev"]
    assert "[dev] dev did it" in team.prompt("rev")
    assert taskstats.life("w", "")[0]["at"] == lines[0]["at"], "one life, from the first run's first line"


def test_a_person_post_before_a_rerun_reaches_the_next_agent(sandbox: Sandbox, team: Team) -> None:
    sandbox.spec("w", {"steps": [DEV, HUM, REV]})
    assert run() == 1, "stopped at the human step"
    board.post("w", "PROJ-8", "person", "merged as #12", kind="person")
    assert run() == 0
    assert "[person] merged as #12" in team.prompt("rev")
    assert "[dev] dev did it" in team.prompt("rev"), "what the steps before said"


def test_a_board_that_cannot_be_written_does_not_stop_the_run(
    sandbox: Sandbox, team: Team, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def full(*a: Any, **kw: Any) -> dict[str, Any]:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(board, "post", full)
    sandbox.spec("w", {"steps": [DEV, REV]})
    assert run() == 0
    assert [s["name"] for s, _ in team.steps] == ["dev", "rev"]
    assert json.loads(paths.runs_log().read_text().splitlines()[-1])["status"] == "done"
    assert "(could not post to the board: [Errno 28] No space left on device)" in capsys.readouterr().out
    assert "Context handed to you so far:\n[dev] dev did it\n" in team.prompt("rev"), "the reply the board lost"


def test_a_board_that_cannot_be_read_does_not_stop_the_run(
    sandbox: Sandbox, team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    paths.board_file("w", "PROJ-8").mkdir(parents=True)  # a folder where the file should be: every read fails
    sandbox.spec("w", {"steps": [DEV, REV, dict(DEV, name="dev2")]})
    team.replies["dev"] = "x" * 5000 + " so: fixed it"
    assert run() == 0
    kept = team.replies["dev"]  # whole, as the board would have kept it
    assert f"Context handed to you so far:\n[dev] {kept}\n[rev] rev did it\n" in team.prompt("dev2")
    assert "(could not read the board: " in capsys.readouterr().out


# ---------- the numbers and the meeting ----------


BOARD = "The task's board, oldest first (each step's reply and what the team posted):\n"


def heard(meeting: str) -> str:
    """The board a meeting turn heard."""
    return meeting.split(BOARD, 1)[1].split("\n\nThis task's numbers:\n", 1)[0]


def test_the_meeting_hears_the_board_as_a_step_reads_it_and_the_numbers(sandbox: Sandbox, team: Team) -> None:
    sandbox.spec("w", {"steps": [DEV, REV]})
    board.post("w", "PROJ-8", "person", "check the replica first", kind="person")
    team.replies["dev"] = "opened https://github.com/o/r/pull/12"
    assert run() == 0
    first = team.meetings[0]
    assert heard(first) == (
        "[person] check the replica first\n[dev] opened https://github.com/o/r/pull/12\n[rev] rev did it"
    )
    assert heard(first) == board.prompt_text("w", "PROJ-8").rsplit("\n[meeting] ", 1)[0], "the meeting's own aside"
    assert "What each step did" not in first, "each reply is on the board, whole"
    assert "\n- time to PR: " in first


def test_numbers_that_cannot_be_measured_leave_the_meeting_in_place(
    sandbox: Sandbox, team: Team, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def locked(*a: Any, **kw: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(taskstats, "typical", locked)
    sandbox.spec("w", {"steps": [DEV, REV]})
    assert run() == 0
    assert "(could not measure this task: database is locked)" in capsys.readouterr().out
    assert len(team.meetings) == 4, "both rounds, both agents"
    assert "This task's numbers:\n(not measured)\n" in team.meetings[0]
    *_, last = board.read("w", "PROJ-8")
    assert last["kind"] == "meeting"
    assert last["text"] == (
        "This task's numbers:\n(not measured)\n"
        f"Facts saved:\n- {NOTE_TAKER['facts'][0]['text']}\nPlaybook changes waiting for your OK: 1"
    ), "the note-taker still ran"


def test_the_meeting_asks_for_facts_worth_keeping(sandbox: Sandbox, team: Team) -> None:
    sandbox.spec("w", {"steps": [DEV]})
    assert run() == 0
    assert "up to 2 facts worth keeping for later tasks" in team.meetings[0]
    assert "each with where in the run it came from" in team.meetings[0]


def test_a_finished_task_saves_its_numbers_once(sandbox: Sandbox, team: Team) -> None:
    sandbox.spec("w", {"steps": [DEV, REV]})
    assert run() == 0
    rows = saved()
    numbers = taskstats.measure("w", "PROJ-8")
    assert sorted(name for name, _, _ in rows) == ["review_rounds", "step_1_s", "step_2_s", "total_s", "waiting_s"]
    assert {name: value for name, value, _ in rows} == numbers
    [started] = {s for _, _, s in rows}
    assert started == taskstats.life("w", "PROJ-8")[0]["at"], "the life's first line"
    assert not taskstats.save("w", "PROJ-8", numbers, started)
    assert len(saved()) == len(rows), "saving the same life again added rows"


def test_a_task_stopped_at_a_human_step_saves_nothing_until_it_finishes(
    sandbox: Sandbox, team: Team, clock: list[datetime.datetime]
) -> None:
    sandbox.spec("w", {"steps": [DEV, HUM, REV]})
    assert run() == 1
    assert taskstats.typical("w") == {}, "a task stopped at a human step saved its numbers"
    clock[0] += datetime.timedelta(days=2)  # the person merges two days later, then re-runs
    assert run() == 0
    numbers = {name: value for name, value, _ in saved()}
    assert 2 * 86400 <= numbers["waiting_s"] < 2 * 86400 + 60, numbers
    assert numbers["total_s"] >= numbers["waiting_s"]


def test_the_page_sees_the_review_rounds_the_run_counted(sandbox: Sandbox, team: Team) -> None:
    sandbox.spec("w", {"steps": [DEV, REV, HUM], "loop": {"from": 1, "to": 2, "max": 3}})
    with page_client() as api:
        assert run() == 1, "three rounds, never LOOKS GOOD, then the human step"
        assert api.get("/api/board?slug=w&key=PROJ-8").json()["numbers"]["review_rounds"] == 3, "while it waits on you"
        assert run() == 0
        assert api.get("/api/board?slug=w&key=PROJ-8").json()["numbers"]["review_rounds"] == 3, "once it finished"
    assert {name: value for name, value, _ in saved()}["review_rounds"] == 3


def test_review_rounds_go_on_counting_when_a_rerun_resumes_at_the_gate(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    replies = {"dev": ["dev 1", "dev 2"], "rev": ["not clean", "NEEDS YOU: a prod write", "LOOKS GOOD"]}

    def ask(step: Step, prompt: str, meeting: bool = False) -> str:
        return "nothing new" if meeting else replies[step["name"]].pop(0)

    monkeypatch.setattr(orchestrator, "ask", ask)
    sandbox.spec("w", {"steps": [DEV, REV], "loop": {"from": 1, "to": 2, "max": 3}})
    assert run() == 1, "the reviewer's gate in round 2"
    assert run() == 0, "the re-run does the reviewer's step again"
    assert replies == {"dev": [], "rev": []}
    assert {name: value for name, value, _ in saved()}["review_rounds"] == 2, "round 1, then round 2 across the gate"
    assert "\n- review rounds: 2\n" in board.read("w", "PROJ-8")[-1]["text"], "the meeting heard the same number"


# ---------- what the meeting keeps and posts ----------


def test_a_fact_the_database_refuses_leaves_the_meetings_outcome(
    sandbox: Sandbox, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(*a: Any, **kw: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(memory, "remember", locked)
    sandbox.spec("w", {"steps": [DEV, REV]})
    assert run() == 0
    last = board.read("w", "PROJ-8")[-1]
    assert last["kind"] == "meeting"
    assert last["text"].endswith("\nFacts saved: none\nPlaybook changes waiting for your OK: 1"), last["text"]


def test_a_note_taker_that_cannot_start_leaves_the_meetings_outcome(
    sandbox: Sandbox, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AI_FACT_CLAUDE", str(sandbox.home / "no-such-claude"))
    sandbox.spec("w", {"steps": [DEV, REV]})
    assert run() == 0
    last = board.read("w", "PROJ-8")[-1]
    assert last["kind"] == "meeting"
    assert last["text"].endswith("\nFacts saved: none\nPlaybook changes waiting for your OK: 0"), last["text"]


def test_a_later_task_on_the_ticket_meets_hearing_the_whole_board(sandbox: Sandbox, team: Team) -> None:
    sandbox.spec("w", {"steps": [DEV, REV]})
    board.post("w", "PROJ-8", "person", "check the replica first", kind="person")
    assert run() == 0
    assert run() == 0  # the same ticket again: a new task
    later = heard([m for m in team.meetings if BOARD in m][-1])
    assert later.startswith("[person] check the replica first\n[dev] dev did it\n[rev] rev did it\n[meeting] ")
    assert later.endswith("\n[dev] dev did it\n[rev] rev did it"), "what a step of it reads"


def test_the_note_taker_hears_the_board_and_the_numbers(sandbox: Sandbox, team: Team) -> None:
    sandbox.spec("w", {"steps": [DEV, REV]})
    board.post("w", "PROJ-8", "person", "check the replica first", kind="person")
    assert run() == 0
    [notes] = [c["stdin"] for c in sandbox.claude_calls() if "--json-schema" in c["argv"]]
    assert "What the team posted on the board:\n[person] check the replica first\n" in notes
    assert "This task's numbers:\n- total time: " in notes


def test_the_meeting_posts_its_outcome_on_the_board(sandbox: Sandbox, team: Team) -> None:
    sandbox.spec("w", {"steps": [DEV, REV]})
    assert run() == 0  # the fake note-taker answers one playbook change and one fact
    *_, last = board.read("w", "PROJ-8")
    assert (last["who"], last["kind"], last["step"]) == ("meeting", "meeting", None)
    assert last["text"].startswith("This task's numbers:\n- total time: "), last["text"]
    assert "\n- review rounds: 0\n" in last["text"]
    assert f"\nFacts saved:\n- {NOTE_TAKER['facts'][0]['text']}\n" in last["text"]
    assert last["text"].endswith("\nPlaybook changes waiting for your OK: 1")


def test_a_meeting_where_nobody_learned_anything_still_posts_its_numbers(sandbox: Sandbox, team: Team) -> None:
    team.says = "nothing new"
    sandbox.spec("w", {"steps": [DEV]})
    assert run() == 0
    last = board.read("w", "PROJ-8")[-1]
    assert last["kind"] == "meeting"
    assert last["text"].startswith("This task's numbers:\n- total time: ")
    assert last["text"].endswith("\nFacts saved: none\nPlaybook changes waiting for your OK: 0")
    assert not [c for c in sandbox.claude_calls() if "--json-schema" in c["argv"]], "a note-taker was asked"
