"""A task's end: after its team meeting it is done, or it moves with everything it posted to one of the factories
its workflow lists under next, and its run starts there on the same ticket. Agents answer in-process; the
note-taker and the decider are the fake claude; starting the next run is recorded, except where a test runs
`ai-fact run` or start_run itself."""

import contextlib
import datetime
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from ai_fact import board, orchestrator, paths, playbooks, runner
from ai_fact.services import runs
from tests.conftest import Sandbox
from tests.fakes.fake_claude import BOARD_SUMMARY
from tests.integration.helpers import ai_fact

ROOT = Path(__file__).resolve().parents[2]
Step = dict[str, Any]
DEV: Step = {"who": "a1", "name": "dev", "do": "fix"}
REV: Step = {"who": "a2", "name": "rev", "do": "review"}
HUM: Step = {"who": "human", "name": "human", "do": "merge"}
TO_REVIEW = {"id": "wf-rev", "slug": "review", "name": "Review", "desc": "reviews the fix"}
TO_SHIP = {"id": "wf-ship", "slug": "ship", "name": "Ship", "desc": "ships it"}
MOVE = json.dumps({"decision": "wf-rev", "why": "the fix needs a review."})


@dataclass
class Team:
    """orchestrator.ask in-process: a step gets replies[name] (else "<name> did it"), a meeting turn a lesson."""

    replies: dict[str, str] = field(default_factory=dict)

    def __call__(self, step: Step, prompt: str, meeting: bool = False) -> str:
        return "read the log first" if meeting else self.replies.get(step["name"], f"{step['name']} did it")


@pytest.fixture
def team(monkeypatch: pytest.MonkeyPatch) -> Team:
    t = Team()
    monkeypatch.setattr(orchestrator, "ask", t)
    return t


@dataclass
class Starts:
    """services.runs.start_run, recorded instead of started: `refuse` is the error it answers (or raises), if any."""

    calls: list[tuple[str, str]] = field(default_factory=list)
    refuse: str = ""
    raises: bool = False

    def __call__(self, slug: str, key: str = "", context: str | None = None) -> dict[str, Any]:
        self.calls.append((slug, key))
        if self.raises:
            raise OSError(self.refuse)
        return {"ok": False, "error": self.refuse} if self.refuse else {"ok": True, "started": slug, "key": key}


@pytest.fixture
def starts(monkeypatch: pytest.MonkeyPatch) -> Starts:
    s = Starts()
    monkeypatch.setattr(runs, "start_run", s)
    return s


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime.datetime]:
    """The orchestrator's clock: each reading is one second after the last, from 2026-12-01 10:00 UTC."""
    t = [datetime.datetime(2026, 12, 1, 10, 0, tzinfo=datetime.UTC)]

    def tick() -> str:
        t[0] += datetime.timedelta(seconds=1)
        return t[0].isoformat(timespec="seconds")

    monkeypatch.setattr(orchestrator, "now", tick)
    return t


def install(sandbox: Sandbox, nxt: tuple[dict[str, str], ...] = (TO_REVIEW,), steps: Any = (DEV, REV)) -> None:
    """Factory fix (name Fix) whose tasks may move to each factory of nxt, every one of them installed as the page
    installs it: its run-spec holds its workflow's id."""
    sandbox.spec(
        "fix", {"id": "wf-fix", "name": "Fix", "desc": "fixes the bug", "steps": list(steps), "next": list(nxt)}
    )
    for c in nxt:
        sandbox.spec(c["slug"], {"id": c["id"], "name": c["name"], "steps": [REV]})


def run(slug: str = "fix", key: str = "PROJ-8") -> Any:
    """One `ai-fact orchestrate <slug> <key>` in this process: its exit code."""
    with pytest.raises(SystemExit) as e:
        orchestrator.main([slug, key])
    return e.value.code


def schema_of(call: dict[str, Any]) -> dict[str, Any]:
    argv = call["argv"]
    return json.loads(argv[argv.index("--json-schema") + 1]) if "--json-schema" in argv else {}


def decider_calls(sandbox: Sandbox) -> list[dict[str, Any]]:
    return [c for c in sandbox.claude_calls() if "decision" in (schema_of(c).get("required") or [])]


def runs_lines() -> list[dict[str, Any]]:
    """The JSON objects of runs.jsonl: a test may put a line in that is not one."""
    out = []
    for ln in paths.runs_log().read_text().splitlines():
        with contextlib.suppress(ValueError):
            out.append(json.loads(ln))
    return [r for r in out if isinstance(r, dict)]


def last_progress() -> tuple[str, str]:
    r = json.loads(paths.progress_file().read_text().splitlines()[-1])
    return r["who"], r["status"]


def decisions(slug: str = "fix", key: str = "PROJ-8") -> list[str]:
    return [p["text"] for p in board.read(slug, key) if p["kind"] == "decision"]


def starts_of_saved_tasks() -> list[str]:
    """The life start of each task of fix PROJ-8 whose numbers were saved."""
    with contextlib.closing(sqlite3.connect(paths.db_file())) as c:
        rows = c.execute("SELECT DISTINCT started FROM task_stats WHERE slug = 'fix' AND key = 'PROJ-8'").fetchall()
    return [s for (s,) in rows]


def assert_done_here(starts: Starts) -> None:
    """The task ended in fix as a done task does: today's runs line and end line, and no run started elsewhere."""
    line = runs_lines()[-1]
    assert list(line) == ["slug", "key", "status", "at", "kind"]
    assert (line["slug"], line["key"], line["status"], line["kind"]) == ("fix", "PROJ-8", "done", "workflow")
    assert last_progress() == ("done", "done")
    assert starts.calls == []


# ---------- no decision to make ----------


@pytest.mark.parametrize(
    "nxt",
    [None, [], [{"id": "wf-fix", "slug": "fix", "name": "Fix"}], [TO_SHIP], ["review", 3, {"id": 1, "slug": "x"}]],
    ids=["no next", "empty", "only itself", "not installed", "not factories"],
)
def test_with_nowhere_to_move_the_task_is_done_as_before_with_no_extra_claude_call(
    sandbox: Sandbox, team: Team, starts: Starts, nxt: Any
) -> None:
    # installed as the page installs it, with its id: "only itself" would otherwise pass the installed check
    sandbox.spec("fix", {"id": "wf-fix", "name": "Fix", "steps": [DEV, REV]} | ({} if nxt is None else {"next": nxt}))
    assert run() == 0
    assert decider_calls(sandbox) == []
    assert len([c for c in sandbox.claude_calls() if "--json-schema" in c["argv"]]) == 1, "the note-taker only"
    assert_done_here(starts)
    assert [p["kind"] for p in board.read("fix", "PROJ-8")] == ["step", "step", "meeting"], "no decision posted"
    assert starts_of_saved_tasks() != []


# ---------- the decider's answer ----------


def test_the_decider_says_done_after_the_meeting_and_the_board_says_why(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", json.dumps({"decision": "done", "why": "the fix\nis merged"}))
    assert run() == 0
    assert len(decider_calls(sandbox)) == 1
    assert [p["kind"] for p in board.read("fix", "PROJ-8")] == ["step", "step", "meeting", "decision"]
    assert decisions() == ["Done: the fix is merged"], "its why on one line"
    assert_done_here(starts)
    assert board.read("review", "PROJ-8") == []


def test_a_move_copies_the_whole_board_to_the_next_factory_and_starts_its_run(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    team.replies["dev"] = "d" * 9990 + " so: fixed"  # a long reply: the board and the copy keep all of it
    board.post("fix", "PROJ-8", "person", "check the replica first", kind="person")
    board.post("fix", "PROJ-8", "dev", "triaged: a null check", kind="step", came_from="Triage")  # moved here before
    assert run() == 0
    mine = board.read("fix", "PROJ-8")
    assert [p["kind"] for p in mine] == ["person", "step", "step", "step", "meeting", "decision"]
    assert mine[-1]["text"] == "Move to Review: the fix needs a review."
    handoff, *copies = board.read("review", "PROJ-8")
    assert (handoff["who"], handoff["kind"], handoff["step"], handoff["text"]) == (
        "Fix",
        "handoff",
        None,
        "Moved here from Fix: the fix needs a review. What it posted follows.",
    )
    assert [(c["who"], c["kind"], c["text"]) for c in copies] == [(p["who"], p["kind"], p["text"]) for p in mine]
    assert copies[2]["text"] == team.replies["dev"], "a step's reply, whole"
    assert [c["from"] for c in copies] == ["Fix", "Triage", "Fix", "Fix", "Fix", "Fix"], "where each was written"
    assert [c["step"] for c in copies] == [None] * 6, "the next factory would name a step number after its own plan"
    assert starts.calls == [("review", "PROJ-8")]
    line = runs_lines()[-1]
    assert list(line) == ["slug", "key", "status", "to", "toId", "why", "at", "kind"]
    assert line | {"at": ""} == {
        "slug": "fix",
        "key": "PROJ-8",
        "status": "moved",
        "to": "review",
        "toId": "wf-rev",
        "why": "the fix needs a review.",
        "at": "",
        "kind": "workflow",
    }
    assert last_progress() == ("done", "moved")
    assert len(starts_of_saved_tasks()) == 1, "its numbers are saved: it finished in this factory"


def test_the_move_is_timed_before_the_next_run_starts(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch, clock: list[datetime.datetime]
) -> None:
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    started_at: list[str] = []
    monkeypatch.setattr(runs, "start_run", lambda slug, key: started_at.append(orchestrator.now()) or {"ok": True})
    assert run() == 0
    assert runs_lines()[-1]["at"] < started_at[0], "the page follows the next run from the move's time"


@pytest.mark.parametrize(
    ("said", "why"),
    [
        (
            json.dumps({"decision": "wf-nope", "why": "x"}),
            'the decider answered "wf-nope", which is not a factory this task can move to',
        ),
        (json.dumps(["wf-rev"]), 'the decider gave no decision (it answered ["wf-rev"])'),
        (
            json.dumps({"decision": 3, "why": "x"}),
            'the decider gave no decision (it answered {"decision": 3, "why": "x"})',
        ),
        (json.dumps({"verdict": "wf-rev"}), 'the decider gave no decision (it answered {"verdict": "wf-rev"})'),
        ("null", "the decider gave no decision (it answered null)"),
        ("fail", "the decider failed: error: overloaded"),
    ],
    ids=["unknown id", "a list", "a number", "no decision field", "no reply", "a failed call"],
)
def test_an_answer_that_is_not_a_decision_leaves_the_task_done_and_says_why(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch, said: str, why: str
) -> None:
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", said)
    assert run() == 0
    assert decisions() == [f"Done: {why}"]
    assert_done_here(starts)
    assert board.read("review", "PROJ-8") == []


def test_a_decider_that_times_out_leaves_the_task_done_and_says_why(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", MOVE)  # what it would answer, too late
    monkeypatch.setenv("FAKE_DECIDER_SLEEP", "10")
    timer = threading.Timer
    monkeypatch.setattr(playbooks.threading, "Timer", lambda _cap, kill: timer(2, kill))  # the 15-minute cap, as 2s
    assert run() == 0
    assert decisions() == ["Done: the decider failed: claude exited with code -9 and no answer"]
    assert_done_here(starts)


def test_the_decider_hears_the_workflow_the_whole_board_and_the_candidates(
    sandbox: Sandbox, team: Team, starts: Starts
) -> None:
    install(sandbox, nxt=(TO_REVIEW, TO_SHIP))
    board.post("fix", "PROJ-8", "person", "check the replica first", kind="person")
    assert run() == 0
    [call] = decider_calls(sandbox)
    prompt = call["stdin"]
    assert prompt.startswith(
        "The Fix workflow has finished a task on PROJ-8: its steps ran and its team met.\nWhat Fix does: fixes the bug\n"
    )
    shown = prompt.split("the team meeting's outcome):\n", 1)[1].split("\n\nThe task can end here", 1)[0]
    assert shown == board.render(board.read("fix", "PROJ-8")[:-1]), "every post before the decision itself"
    for line in ("[person] check the replica first", "[dev] dev did it", "[rev] rev did it", "[meeting] "):
        assert line in shown, line
    assert "(id: name: what it does):\n- wf-rev: Review: reviews the fix\n- wf-ship: Ship: ships it\n\n" in prompt
    argv = call["argv"]
    assert argv[argv.index("--system-prompt") + 1] == playbooks.ONLY_JSON
    assert argv[argv.index("--tools") + 1] == ""
    assert "--no-session-persistence" in argv
    assert schema_of(call) == {
        "type": "object",
        "required": ["decision", "why"],
        "properties": {
            "decision": {"type": "string", "enum": ["done", "wf-rev", "wf-ship"]},
            "why": {"type": "string"},
        },
    }


def test_a_step_the_meeting_and_the_decider_read_the_same_board_text(
    sandbox: Sandbox, starts: Starts, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Past the limit, so one summary stands in for the oldest posts: each reader gets the text board.prompt_text
    gives, and the meeting and the decider see it with only the posts added since."""
    install(sandbox, steps=(DEV,))
    for k in range(1, 31):  # an earlier task's replies on the ticket's board: 90,000 bytes as a prompt shows them
        board.post("fix", "PROJ-8", "dev", f"{k:03d} " + "x" * 2970 + f"\nso: step {k:03d} done", step=1, kind="step")
    texts: list[str] = []
    real = board.prompt_text
    monkeypatch.setattr(board, "prompt_text", lambda *a: texts.append(real(*a)) or texts[-1])
    asked: list[tuple[bool, str]] = []
    monkeypatch.setattr(
        orchestrator, "ask", lambda step, prompt, meeting=False: asked.append((meeting, prompt)) or "ok"
    )
    assert run() == 0
    step, meeting, decider = texts
    assert step.startswith("(a summary of the 21 oldest posts, made by Claude: the whole board is in the factory view)")
    assert meeting == f"{step}\n[dev] ok"
    assert decider.startswith(f"{meeting}\n[meeting] ")
    [(_, dev)] = [(m, p) for m, p in asked if not m]
    assert f"Context handed to you so far:\n{step}\n\nYour step: fix\n" in dev
    assert all(f"what the team posted):\n{meeting}\n\nThis task's numbers:" in p for m, p in asked if m)
    [notes] = [c["stdin"] for c in sandbox.claude_calls() if "changes" in (schema_of(c).get("required") or [])]
    assert f"What the team posted on the board:\n{meeting}\n\n" in notes
    [call] = decider_calls(sandbox)
    assert f"the team meeting's outcome):\n{decider}\n\nThe task can end here" in call["stdin"]
    assert len([c for c in sandbox.claude_calls() if any(a.startswith(BOARD_SUMMARY) for a in c["argv"])]) == 1


def test_a_factory_that_is_not_installed_is_not_offered(sandbox: Sandbox, team: Team, starts: Starts) -> None:
    install(sandbox)
    sandbox.spec("fix", {"name": "Fix", "steps": [DEV, REV], "next": [TO_REVIEW, TO_SHIP]})  # ship: not installed
    assert run() == 0
    [call] = decider_calls(sandbox)
    assert "- wf-rev: Review: reviews the fix\n" in call["stdin"]
    assert "wf-ship" not in call["stdin"]
    assert schema_of(call)["properties"]["decision"]["enum"] == ["done", "wf-rev"]


@pytest.mark.parametrize(
    "there",
    [
        {"kind": "workflow", "id": "wf-other", "name": "ship", "steps": [DEV]},
        {"kind": "playbook", "skillPath": "~/.claude/skills/ship/SKILL.md", "prompt": "Watch."},
        {"kind": "workflow", "name": "Ship", "steps": [REV]},
    ],
    ids=["another workflow", "a playbook", "no id"],
)
def test_a_next_slug_whose_run_spec_is_not_that_workflows_is_not_offered(
    sandbox: Sandbox, team: Team, starts: Starts, there: dict[str, Any]
) -> None:
    """A slug holds one run-spec: a move to Ship would run whatever is installed there, so only Ship's own counts."""
    install(sandbox, nxt=(TO_REVIEW, TO_SHIP))
    sandbox.spec("ship", there)
    assert run() == 0
    [call] = decider_calls(sandbox)
    assert "wf-ship" not in call["stdin"]
    assert schema_of(call)["properties"]["decision"]["enum"] == ["done", "wf-rev"]


# ---------- a move that cannot happen ----------


def test_the_next_factory_already_running_the_ticket_leaves_the_task_done_with_nothing_copied(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    log = paths.log_file("review", "PROJ-8")
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(f"=== run review PROJ-8 2026-12-01T10:00:00+00:00 pid={os.getpid()} ===\n")  # alive: this test
    assert runner.latest_run("review", "PROJ-8")[1] is True
    assert run() == 0
    assert decisions() == ["Move to Review: the fix needs a review.", "Done: PROJ-8 is already running in Review."]
    assert board.read("review", "PROJ-8") == []
    assert_done_here(starts)


@pytest.mark.parametrize("raises", [False, True], ids=["refused", "raised"])
def test_a_start_that_fails_leaves_the_task_done_and_both_boards_say_why(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch, raises: bool
) -> None:
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    starts.refuse = "PROJ-8 is already running in review"  # it started between the check and the start
    starts.raises = raises
    assert run() == 0
    assert starts.calls == [("review", "PROJ-8")]
    assert decisions()[-1] == "Done: Review did not start: PROJ-8 is already running in review"
    last = board.read("review", "PROJ-8")[-1]
    assert (last["who"], last["kind"], last["text"]) == (
        "Fix",
        "handoff",
        "The move from Fix did not start here: PROJ-8 is already running in review",
    )
    starts.calls.clear()
    assert_done_here(starts)


@pytest.mark.parametrize(
    "then", [None, {"id": "wf-other", "name": "Review it", "steps": [DEV]}], ids=["uninstalled", "another workflow"]
)
def test_a_next_factory_uninstalled_while_the_decider_answered_leaves_the_task_done(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch, then: Any
) -> None:
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    real = orchestrator.decide

    def decide_then_uninstall(*a: Any) -> Any:
        out = real(*a)
        if then is None:
            paths.run_spec("review").unlink()
        else:  # a workflow whose name makes the same slug installed over it: a move would run its steps
            sandbox.spec("review", then)
        return out

    monkeypatch.setattr(orchestrator, "decide", decide_then_uninstall)
    assert run() == 0
    assert decisions() == ["Move to Review: the fix needs a review.", "Done: Review is not installed any more."]
    assert board.read("review", "PROJ-8") == []
    assert_done_here(starts)


ASK: Step = {"who": "human", "name": "human", "do": "approve the prod write"}
SHIP_IT: Step = {"who": "a3", "name": "shipper", "do": "write to prod now"}


@pytest.mark.parametrize(
    "how", ["at a person's step", "at its last step, a person's", "at a gate", "killed in its meeting"]
)
def test_a_move_into_a_factory_whose_task_waits_for_a_person_does_not_happen(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    """A run started there would carry on from its resume cursor, past the person's step (or at the gate's step,
    as if the person had acted): the task is done here, nothing is copied, and the cursor is left for the person's
    continue."""
    install(sandbox)
    steps = {"at a person's step": [REV, ASK, SHIP_IT], "at its last step, a person's": [REV, ASK]}.get(how, [REV])
    sandbox.spec("review", {"id": "wf-rev", "name": "Review", "steps": steps})
    if how == "killed in its meeting":  # what a run killed in its end meeting leaves: a re-run holds only the meeting
        state = {"i": 1, "rounds": 0, "met": False, "hist": [[1, "rev", "ok"]], "outs": {"1": ["rev", "ok"]}}
        paths.run_state("review", "PROJ-8").write_text(json.dumps(state))
    else:
        if how == "at a gate":
            team.replies["rev"] = "NEEDS YOU: a prod write"
        assert run("review") == 1, "the ticket's task in review stopped for a person"
        team.replies.clear()
    cursor = paths.run_state("review", "PROJ-8").read_text()
    assert json.loads(cursor)["i"] == {"at a gate": 0, "killed in its meeting": 1}.get(how, 2), "where it goes on"
    theirs = board.read("review", "PROJ-8")
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    assert run() == 0
    assert decisions()[-1] == "Done: PROJ-8 is waiting for a person in Review: continue it there first."
    assert board.read("review", "PROJ-8") == theirs, "nothing copied onto its board"
    assert paths.run_state("review", "PROJ-8").read_text() == cursor
    assert_done_here(starts)


def wait_idle(slug: str, key: str) -> str:
    """The newest run of slug on key once it is over."""
    for _ in range(600):
        text, going = runner.latest_run(slug, key)
        if going is False:
            return text
        time.sleep(0.1)
    raise AssertionError(f"{slug} {key} never ended")


def test_a_real_move_never_carries_on_past_a_persons_step_in_the_next_factory(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With real runs: Review stopped at a person's step, then Fix moved the ticket there. Review's next steps (a
    prod write) must not run, and the person's continue still goes on after their step."""
    rev = {"who": "a2", "name": "rev", "do": "review it"}
    sandbox.spec("fix", {"kind": "workflow", "id": "wf-fix", "name": "Fix", "steps": [DEV], "next": [TO_REVIEW]})
    sandbox.spec("review", {"kind": "workflow", "id": "wf-rev", "name": "Review", "steps": [rev, ASK, SHIP_IT]})
    assert ai_fact("run", "review", "PROJ-5").returncode == 1
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    assert ai_fact("run", "fix", "PROJ-5").returncode == 0
    assert paths.log_file("review", "PROJ-5").read_text().count("=== run review ") == 1, "no run started there"
    assert [(r["slug"], r["status"]) for r in runs_lines()] == [("review", "needs-you"), ("fix", "done")]
    assert decisions("fix", "PROJ-5")[-1] == "Done: PROJ-5 is waiting for a person in Review: continue it there first."
    prompts = [c["argv"][-1] for c in sandbox.claude_calls() if c["argv"]]
    assert not [p for p in prompts if "Your step: write to prod now" in p]
    assert ai_fact("run", "review", "PROJ-5").returncode == 0, "the person did their step and continued"
    assert "(resuming review PROJ-5 at step 3)" in wait_idle("review", "PROJ-5")
    assert [p for p in (c["argv"][-1] for c in sandbox.claude_calls()) if "Your step: write to prod now" in p]


def test_a_move_runs_jsonl_cannot_record_never_starts_the_next_run(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The 5-move cap counts the moved lines in runs.jsonl. One it could not add would let two factories hand the
    ticket back and forth for ever, each hop a paid run: so runs.jsonl is opened before the next run starts."""
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    real = open

    def read_only(file: Any, mode: str = "r", *a: Any, **k: Any) -> Any:  # runs.jsonl as another user's file
        if str(file) == str(paths.runs_log()) and mode[0] in "aw":
            raise PermissionError(13, "Permission denied", str(file))
        return real(file, mode, *a, **k)

    monkeypatch.setattr(orchestrator, "open", read_only, raising=False)
    with pytest.raises(PermissionError):  # its own line cannot be written either: the run fails, as before
        orchestrator.main(["fix", "PROJ-8"])
    assert starts.calls == []
    assert decisions()[-1].startswith("Done: the move to Review stopped ([Errno 13] Permission denied")
    assert board.read("review", "PROJ-8") == [], "nothing copied"
    assert last_progress() == ("done", "done")


def test_a_move_made_elsewhere_while_the_decider_answered_counts_toward_the_cap(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch, clock: list[datetime.datetime]
) -> None:
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", MOVE)

    def moved(at: str) -> str:
        return json.dumps({"slug": "docs", "key": "PROJ-8", "status": "moved", "to": "fix", "at": at}) + "\n"

    with open(paths.runs_log(), "a") as f:
        f.writelines(moved(f"2026-12-01T0{h}:00:00+00:00") for h in range(9))
    real = orchestrator.decide

    def decide_meanwhile(*a: Any) -> Any:
        out = real(*a)
        with open(paths.runs_log(), "a") as f:  # its tenth move, by another factory, while this one decided
            f.write(moved("2026-12-01T09:30:00+00:00"))
        return out

    monkeypatch.setattr(orchestrator, "decide", decide_meanwhile)
    assert run() == 0
    assert decisions()[-1] == "Done: PROJ-8 moved 10 times in the last 24 hours, the most a ticket may."
    assert board.read("review", "PROJ-8") == []
    assert_done_here(starts)


START_ONE = """
import json, pathlib, sys, time
from ai_fact.services import runs
pathlib.Path(sys.argv[1], sys.argv[2]).touch()
while not pathlib.Path(sys.argv[1], "go").exists():
    time.sleep(0.005)
print(json.dumps(runs.start_run("review", "PROJ-7")))
"""


def test_two_starts_of_one_ticket_at_once_start_it_once(sandbox: Sandbox, tmp_path: Path) -> None:
    """The server and a moving task's orchestrator are separate processes: their checks that the ticket is not
    running and their starts must not interleave, or both pass and a second runner is refused into the live log."""
    sandbox.spec("review", {"kind": "workflow", "id": "wf-rev", "name": "Review", "steps": [REV]})
    ps = [
        subprocess.Popen(
            [sys.executable, "-c", START_ONE, str(tmp_path), f"ready{i}"], stdout=subprocess.PIPE, text=True
        )
        for i in range(2)
    ]
    for _ in range(600):  # both at the line
        if (tmp_path / "ready0").exists() and (tmp_path / "ready1").exists():
            break
        time.sleep(0.01)
    (tmp_path / "go").touch()
    said = sorted((json.loads(p.communicate(timeout=60)[0]) for p in ps), key=lambda r: r["ok"])
    assert said == [
        {"ok": False, "error": "PROJ-7 is already running in review"},
        {"ok": True, "started": "review", "key": "PROJ-7"},
    ]
    wait_idle("review", "PROJ-7")
    log = paths.log_file("review", "PROJ-7").read_text()
    assert log.count("=== run review PROJ-7 ") == 1, log
    assert "already running" not in log, log


@pytest.mark.parametrize("seen", [True, False], ids=["the other run is going", "nothing is going"])
def test_a_ticket_run_that_stops_before_its_first_log_line_did_not_start(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, seen: bool
) -> None:
    """Another run marked the ticket after this start's own check (one started outside the lock, or slower than 5s
    to its first line): the runner refuses, and the start says it did not start. Unseen, it reads as any failure."""
    sandbox.spec("review", {"kind": "workflow", "id": "wf-rev", "name": "Review", "steps": [REV]})
    log = paths.log_file("review", "PROJ-7")
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(f"=== run review PROJ-7 2026-12-01T10:00:00+00:00 pid={os.getpid()} ===\n")  # alive: this test
    real, calls = runner.latest_run, [0]

    def late(slug: str, key: str = "") -> Any:  # the start's own check misses it
        calls[0] += 1
        return real(slug, key) if seen and calls[0] > 1 else ("", None)

    monkeypatch.setattr(runner, "latest_run", late)
    why = "is already running in" if seen else "stopped (exit code 1) before it started in"
    assert runs.start_run("review", "PROJ-7") == {"ok": False, "error": f"PROJ-7 {why} review"}
    assert log.read_text().endswith("PROJ-7 is already running in review\n"), "what the runner said"


def test_two_factories_moving_one_ticket_into_one_at_once_start_it_once(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Fix and Docs finish PROJ-7 together and both move it to Review: one run starts there, with one handoff on
    its board; the other move is done where it was, and its board says why."""
    writer = {"who": "a4", "name": "writer", "do": "write the docs"}
    sandbox.spec("fix", {"kind": "workflow", "id": "wf-fix", "name": "Fix", "steps": [DEV], "next": [TO_REVIEW]})
    sandbox.spec("docs", {"kind": "workflow", "id": "wf-docs", "name": "Docs", "steps": [writer], "next": [TO_REVIEW]})
    sandbox.spec("review", {"kind": "workflow", "id": "wf-rev", "name": "Review", "steps": [REV]})
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    (tmp_path / "deciders").mkdir()
    monkeypatch.setenv("FAKE_DECIDER_BARRIER", str(tmp_path / "deciders"))  # both answer at the same moment
    both = [threading.Thread(target=ai_fact, args=("run", s, "PROJ-7")) for s in ("fix", "docs")]
    for t in both:
        t.start()
    for t in both:
        t.join()
    wait_idle("review", "PROJ-7")
    log = paths.log_file("review", "PROJ-7").read_text()
    assert log.count("=== run review PROJ-7 ") == 1, log
    assert "already running" not in log, log
    ends = {r["slug"]: r["status"] for r in runs_lines() if r["slug"] in ("fix", "docs")}
    assert sorted(ends.values()) == ["done", "moved"], ends
    [late] = [s for s, status in ends.items() if status == "done"]
    assert decisions(late, "PROJ-7")[-1] == "Done: PROJ-7 is already running in Review."
    handoffs = [p["text"] for p in board.read("review", "PROJ-7") if p["kind"] == "handoff"]
    assert len(handoffs) == 1, handoffs
    assert handoffs[0].startswith(f"Moved here from {'Docs' if late == 'fix' else 'Fix'}: "), handoffs


def test_a_copy_that_fails_leaves_the_task_done_and_the_next_run_unstarted(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    paths.board_file("review", "PROJ-8").mkdir(parents=True)  # a board no post can be added to
    assert run() == 0
    assert decisions()[-1].startswith("Done: the move to Review stopped ([Errno 21] Is a directory")
    assert_done_here(starts)


def test_a_board_that_cannot_be_read_leaves_the_task_done_without_asking(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    paths.board_file("fix", "PROJ-8").mkdir(parents=True)
    assert run() == 0
    assert decider_calls(sandbox) == []
    assert "(the decision stopped: [Errno 21] Is a directory" in capsys.readouterr().out
    assert_done_here(starts)


def test_a_ticket_that_moved_ten_times_in_a_day_is_done_without_asking(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch, clock: list[datetime.datetime]
) -> None:
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", MOVE)

    def moved(key: str, at: str) -> str:
        return json.dumps({"slug": "review", "key": key, "status": "moved", "to": "fix", "at": at}) + "\n"

    with open(paths.runs_log(), "a") as f:  # nine moves of PROJ-8 in the 24 hours before the clock's now
        f.writelines(moved("PROJ-8", f"2026-12-01T0{h}:00:00+00:00") for h in range(9))
        f.write(moved("PROJ-8", "2026-11-30T09:59:00+00:00"))  # just over 24 hours before
        f.write(moved("PROJ-9", "2026-12-01T09:00:00+00:00"))  # another ticket's
        f.write('{"slug": "review", "key": "PROJ-8", "status": "moved"}\n')  # no time: not counted
        f.write('{"slug": "fix", "key": "PROJ-8", "status": "done", "at": "2026-12-01T09:00:00+00:00"}\n[1]\n{"st\n')
    assert run() == 0, "its tenth move"
    assert runs_lines()[-1]["status"] == "moved"
    assert run() == 0, "the ticket again: an eleventh move would pass the cap"
    assert decisions()[-1] == "Done: PROJ-8 moved 10 times in the last 24 hours, the most a ticket may."
    assert len(decider_calls(sandbox)) == 1, "no claude call at the cap"
    assert starts.calls == [("review", "PROJ-8")]
    assert runs_lines()[-1]["status"] == "done"


# ---------- only at a task's real end ----------


def test_a_stop_at_a_persons_step_or_a_gate_decides_nothing(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(sandbox, steps=(DEV, HUM, REV))
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    assert run() == 1, "stopped at the human step"
    install(sandbox)
    team.replies["rev"] = "NEEDS YOU: a prod write"
    assert run(key="PROJ-9") == 1, "a gate"
    assert decider_calls(sandbox) == []
    assert decisions() == decisions(key="PROJ-9") == []
    assert [r["status"] for r in runs_lines()] == ["needs-you", "needs-you"]
    assert starts.calls == []


@pytest.mark.parametrize("steps", [(DEV, HUM, REV), (DEV, REV, HUM)], ids=["person mid-way", "person last"])
def test_a_run_resumed_after_a_persons_step_decides_at_its_real_end(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch, steps: Any
) -> None:
    install(sandbox, steps=steps)
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    assert run() == 1
    assert decider_calls(sandbox) == []
    assert run() == 0, "the re-run after the person's step"
    assert len(decider_calls(sandbox)) == 1
    mine = board.read("fix", "PROJ-8")
    assert [p["kind"] for p in mine] == ["step", "step", "meeting", "decision"], "one meeting, then the decision"
    assert [c["text"] for c in board.read("review", "PROJ-8")[1:]] == [p["text"] for p in mine], "both runs' posts"
    assert starts.calls == [("review", "PROJ-8")]
    assert runs_lines()[-1]["status"] == "moved"


def test_a_task_stopped_while_it_decides_starts_over_at_step_1_as_the_readme_says(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A task that ends deletes its cursor once its meeting is over, before the decision: a stop while the decider
    answers leaves none, so the re-run does every step again. The README must not promise more than that."""
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    decide = orchestrator.decide

    def stopped(*_: Any) -> Any:
        raise KeyboardInterrupt  # a kill, or the page's Stop, while the decider's call runs

    monkeypatch.setattr(orchestrator, "decide", stopped)
    with pytest.raises(KeyboardInterrupt):
        orchestrator.main(["fix", "PROJ-8"])
    assert not paths.run_state("fix", "PROJ-8").exists()
    monkeypatch.setattr(orchestrator, "decide", decide)
    assert run() == 0
    assert [p["who"] for p in board.read("fix", "PROJ-8") if p["kind"] == "step"] == ["dev", "rev", "dev", "rev"]
    assert starts.calls == [("review", "PROJ-8")]
    readme = " ".join((ROOT / "README.md").read_text().split())
    assert "A task that is stopped or killed part way starts again at the step it was on" not in readme
    assert "a task stopped while it decides where to go next starts over at step 1" in readme


# ---------- the boards ----------


def test_a_torn_line_on_the_board_is_skipped_and_the_rest_moves(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    board.post("fix", "PROJ-8", "person", "check the replica first", kind="person")
    with open(paths.board_file("fix", "PROJ-8"), "ab") as fh:
        fh.write(b'{"who": "person", "kind": "person", "text": "  "}\n')  # hand-edited: nothing to move
        fh.write(b'{"at": "2026-12-01T10:00:00Z", "who": "person", "te')  # torn: no end, no newline
    assert run() == 0
    mine = board.read("fix", "PROJ-8")
    assert [p["kind"] for p in mine] == ["person", "person", "step", "step", "meeting", "decision"]
    assert [c["text"] for c in board.read("review", "PROJ-8")[1:]] == [p["text"] for p in mine if p["text"].strip()]
    prompt = decider_calls(sandbox)[0]["stdin"]
    assert "[person] check the replica first\n" in prompt
    assert "\n[dev] dev did it\n[rev] rev did it\n" in prompt


def test_a_second_move_from_one_factory_copies_only_the_second_tasks_posts(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    assert run() == 0, "the first task moves to review"
    time.sleep(1.1)  # times are whole seconds: the next task starts in a later one, as it would after a real move
    team.replies["dev"] = "fixed it again"
    assert run() == 0, "the ticket's next task in fix moves on too"
    mine = board.read("fix", "PROJ-8")
    assert [p["kind"] for p in mine] == ["step", "step", "meeting", "decision"] * 2
    there = board.read("review", "PROJ-8")
    second = max(i for i, p in enumerate(there) if p["kind"] == "handoff")
    assert second == 5, "the first copy: its handoff and the first task's four posts"
    assert [(c["who"], c["kind"], c["text"]) for c in there[second + 1 :]] == [
        (p["who"], p["kind"], p["text"]) for p in mine[4:]
    ], "the second task's posts only"
    assert there[second + 1]["text"] == "fixed it again"


def test_a_ticket_that_comes_back_is_a_new_task_with_its_own_numbers_that_reads_the_whole_board(
    sandbox: Sandbox, team: Team, starts: Starts, monkeypatch: pytest.MonkeyPatch
) -> None:
    install(sandbox)
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    assert run() == 0, "moved on to review"
    time.sleep(1.1)  # times are whole seconds: the next task starts in a later one, as it would after a real move
    monkeypatch.setenv("FAKE_DECISION", json.dumps({"decision": "done", "why": "merged"}))
    assert run() == 0, "back in fix: a new task"
    assert len(starts_of_saved_tasks()) == 2, "each task's numbers, saved once"
    second = decider_calls(sandbox)[1]["stdin"]
    assert "\n[decision] Move to Review: the fix needs a review.\n" in second, "the decider reads what a step reads"


def test_a_real_move_starts_the_next_factorys_run_which_sees_everything(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`ai-fact run` as launchd starts it: every claude call the fake, and the next run a real detached process."""
    rev = {"who": "a2", "name": "rev", "do": "review it"}
    sandbox.spec("fix", {"kind": "workflow", "id": "wf-fix", "name": "Fix", "steps": [DEV], "next": [TO_REVIEW]})
    sandbox.spec("review", {"kind": "workflow", "id": "wf-rev", "name": "Review", "steps": [rev]})
    monkeypatch.setenv("FAKE_DECISION", MOVE)
    r = ai_fact("run", "fix", "PROJ-5")
    assert r.returncode == 0, paths.log_file("fix", "PROJ-5").read_text()
    for _ in range(600):  # the review run, started by the move
        text, going = runner.latest_run("review", "PROJ-5")
        if going is False:
            break
        time.sleep(0.1)
    assert text.endswith("=== end: done ===\n"), text
    assert sorted((r["slug"], r["status"]) for r in runs_lines()) == [("fix", "moved"), ("review", "done")]
    handoff, dev, meeting, decision, rev_step, *_ = board.read("review", "PROJ-5")
    assert handoff["text"] == "Moved here from Fix: the fix needs a review. What it posted follows."
    assert (dev["from"], dev["who"], meeting["kind"], decision["kind"]) == ("Fix", "dev", "meeting", "decision")
    assert "from" not in rev_step
    assert rev_step["who"] == "rev"
    prompt = next(c["argv"][-1] for c in sandbox.claude_calls() if "review it" in c["argv"][-1])
    assert "[from Fix] [dev] fake reply" in prompt, "review's agent got fix's work on its board"
