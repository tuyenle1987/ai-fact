"""The team meeting once a run's agents are done, across the orchestrator and the playbooks.

Each agent speaks hearing the ones before it, then answers everyone once; its changes wait for a person, and
its facts worth keeping go into the knowledge store at once; approving writes exactly the diff shown (to a
hand-made skill too); approved rules reach every later step of that workflow; a workflow's own skill is skipped.
Agents and the note-taker answer in-process, as in the old self-check, so a test can kill a run mid-meeting.
"""

import contextlib
import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from ai_fact import board, knowledge, memory, orchestrator, paths
from ai_fact import playbooks as pb
from tests.conftest import Sandbox

Step = dict[str, Any]
DEV: Step = {"who": "a1", "name": "dev", "do": "fix"}
HUM: Step = {"who": "human", "name": "human", "do": "merge"}
REV: Step = {"who": "a2", "name": "rev", "do": "review"}
STEPS = [DEV, HUM, REV, dict(DEV, do="fix again")]
HIST = [(1, "dev", "x" * 400 + " so: fixed it"), (3, "rev", "LOOKS GOOD")]

FOUR_CHANGES = {
    "changes": [
        {"playbook": "hand-made", "rules": "- check the logs first", "reason": "both hit it"},
        {
            "playbook": "Log Checks",
            "description": "Use when a run needs its logs",
            "rules": "check the logs first\n* then the code",
            "reason": "new",
        },
        {"playbook": "w", "rules": "- x", "reason": "a workflow's own skill"},
        {"playbook": "", "rules": "- y", "reason": "no name"},
    ]
}
AGAIN = {"changes": [{"playbook": "hand-made", "rules": "- check the logs first", "reason": "again"}]}


@dataclass
class Team:
    monkeypatch: pytest.MonkeyPatch
    heard: list[str] = field(default_factory=list)  # every prompt an agent got
    notes: list[str] = field(default_factory=list)  # every prompt the note-taker got
    kill: list[int] = field(default_factory=list)  # set: the next meeting turn dies, like a killed run

    def ask(self, step: Step, prompt: str, **kw: Any) -> str:
        if self.kill and prompt.startswith("Team meeting"):
            self.kill.clear()
            raise SystemExit("killed mid-meeting")
        self.heard.append(prompt)
        return {"polite": "done, it needs your review", "gated": "NEEDS YOU: a prod write"}.get(
            step["name"], f"{step['name']} says check the logs first"
        )

    def note_taker(self, answer: dict[str, Any]) -> None:
        self.monkeypatch.setattr(pb, "claude", lambda prompt, **kw: self.notes.append(prompt) or answer)

    def met_in(self, name: str) -> bool:
        """One orchestrator run of runs/<name>.json on PROJ-8 (a second call continues it): did they meet?"""
        self.heard.clear()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.suppress(SystemExit):
            orchestrator.main([name, "PROJ-8"])
        return any(h.startswith("Team meeting") for h in self.heard)


@pytest.fixture
def team(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, hand_made: Path) -> Team:
    t = Team(monkeypatch)
    monkeypatch.setattr(orchestrator, "ask", t.ask)
    t.note_taker(FOUR_CHANGES)
    sandbox.spec("w", {})  # w is an installed workflow: the note-taker may not change its own skill
    return t


@pytest.fixture
def met_twice(team: Team, hand_made: Path) -> str:
    """Two runs' meetings, the second before anyone approved the first one's. Returns hand-made as it was."""
    before = hand_made.read_text()
    for key in ("PROJ-7", "PROJ-7b"):  # each run's replies, on its board
        for n, who, out in HIST:
            board.post("w", key, who, out, step=n, kind="step")
    orchestrator.meeting(STEPS, "w", "PROJ-7", HIST)
    orchestrator.meeting(STEPS, "w", "PROJ-7b", HIST)  # the next run's meeting, before anyone approved the first one's
    return before


def learned() -> list[dict[str, Any]]:
    return [p for p in pb.load("proposals.json", []) if p["action"] == "learn"]


def open_proposals() -> int:
    return sum(p["status"] == "open" for p in pb.load("proposals.json", []))


def skill(slug: str) -> Path:
    return paths.skills_dir() / slug / "SKILL.md"


@pytest.fixture
def approved(met_twice: str) -> None:
    """A person approved the first meeting's two changes and dismissed the second meeting's."""
    ps = learned()
    for p in ps[:2]:
        pb.act("apply", p["id"])
    for p in ps[2:]:
        pb.act("dismiss", p["id"])


# ---------- the meeting ----------


@pytest.mark.usefixtures("met_twice")
def test_each_agent_speaks_hearing_the_ones_before_it(team: Team) -> None:
    heard = team.heard
    assert len(heard) == 8, heard
    assert "(you speak first)" in heard[0]
    assert "- dev: dev says check the logs first" in heard[1], heard


@pytest.mark.usefixtures("met_twice")
def test_in_the_second_round_the_first_speaker_hears_everyone(team: Team) -> None:
    heard = team.heard
    assert heard[2].startswith("Team meeting, second round")
    assert "- rev: rev says check the logs first" in heard[2], "in the second round the first speaker hears everyone"


@pytest.mark.usefixtures("met_twice")
def test_each_steps_reply_reaches_the_agents_and_the_note_taker(team: Team) -> None:
    heard, notes = team.heard, team.notes
    why = "each step's reply, on the board, reaches the agents and the note-taker"
    assert "\n[dev] " + "x" * 400 + " so: fixed it\n[rev] LOOKS GOOD\n" in heard[0], why
    assert "\n[dev] " + "x" * 400 + " so: fixed it\n[rev] LOOKS GOOD\n" in notes[0], why
    assert "step 1 [dev]: " + "x" * 287 + " so: fixed it" in notes[0], "and its step record"


def test_no_playbook_is_written_before_a_person_approves(met_twice: str, hand_made: Path) -> None:
    before = met_twice
    assert hand_made.read_text() == before, "a playbook was written before a person approved"
    assert not skill("log-checks").parent.exists(), "a playbook was written before a person approved"


@pytest.mark.usefixtures("met_twice")
def test_each_meeting_offers_one_change_per_playbook_it_may_change() -> None:
    ps = learned()
    assert [p["targets"] for p in ps] == [["hand-made"], ["log-checks"]] * 2, ps
    assert len({p["id"] for p in ps}) == 4, ps
    assert ps[1]["new"], ps
    assert not ps[0]["new"], ps
    assert ps[1]["rules"] == "- check the logs first\n- then the code", ps


def test_approving_writes_exactly_the_diff_shown_and_only_once(met_twice: str, hand_made: Path) -> None:
    before, ps = met_twice, learned()
    assert all(pb.act("apply", p["id"])["ok"] for p in ps[:2])
    assert not pb.act("apply", ps[0]["id"])["ok"], "each change applies once"
    assert not any(pb.act("apply", p["id"])["ok"] for p in ps[2:]), (
        "a change whose playbook changed since its meeting got written"
    )
    assert all(pb.act("dismiss", p["id"])["ok"] for p in ps[2:])
    assert hand_made.read_text() == before.rstrip("\n") + "\n\n## Learned from runs\n- check the logs first\n"
    assert pb.skill_owned("log-checks")
    assert skill("log-checks").read_text().endswith("## Learned from runs\n- check the logs first\n- then the code\n")


@pytest.mark.usefixtures("met_twice")
def test_the_square_shows_what_was_said(sandbox: Sandbox) -> None:
    assert any(json.loads(ln).get("said") for ln in (sandbox.data / "runs" / "progress.jsonl").read_text().splitlines())


# ---------- facts worth keeping ----------

FACT = {"text": "the orders table has 75M rows", "space": "database", "topic": "orders"}


def facts() -> list[dict[str, Any]]:
    """Every entry of the shared knowledge store, newest first."""
    return memory.recall(knowledge.SCOPE, k=50, kinds=["index"])["results"]


def test_the_meetings_facts_go_into_the_knowledge_store_without_approval(team: Team) -> None:
    team.note_taker({"changes": [], "facts": [FACT]})
    orchestrator.meeting(STEPS, "w", "PROJ-7", HIST)
    assert "Also list up to 5 facts worth keeping for later tasks" in team.notes[0]
    [r] = memory.recall(knowledge.SCOPE, "orders table", kinds=["index"])["results"]
    assert (r["text"], r["meta"]) == (
        "the orders table has 75M rows",
        {"space": "database", "topic": "orders", "source": "meeting", "ref": "w PROJ-7"},
    )
    assert pb.load("proposals.json", []) == [], "a fact was made a change that waits for a person"


def test_a_fact_stored_word_for_word_is_not_saved_again(team: Team) -> None:
    team.note_taker({"changes": [], "facts": [FACT]})
    orchestrator.meeting(STEPS, "w", "PROJ-7", HIST)
    team.note_taker({"changes": [], "facts": [FACT, dict(FACT, text="the orders table has 76M rows")]})
    orchestrator.meeting(STEPS, "w", "PROJ-7b", HIST)
    assert [r["text"] for r in facts()] == ["the orders table has 76M rows", "the orders table has 75M rows"]


def test_a_copy_saved_before_the_embedder_came_is_still_found_word_for_word(team: Team) -> None:
    team.note_taker({"changes": [], "facts": [FACT]})
    orchestrator.meeting(STEPS, "w", "PROJ-7", HIST)  # no embedder: saved with no vector
    memory.set_embedder("fake", lambda ts: [[1.0, float(len(t))] for t in ts])
    memory.remember(knowledge.SCOPE, "the cart table has 2M rows", {"space": "database"}, kind="index")
    orchestrator.meeting(STEPS, "w", "PROJ-7b", HIST)
    assert [r["text"] for r in facts()].count(FACT["text"]) == 1


def test_a_copy_below_newer_entries_is_still_found_word_for_word(team: Team) -> None:
    team.note_taker({"changes": [], "facts": [FACT]})
    orchestrator.meeting(STEPS, "w", "PROJ-7", HIST)
    for i in range(6):  # newer, and holding the fact's words: a top few would show only these
        memory.remember(knowledge.SCOPE, f"the orders table has {i} indexes", {}, kind="index")
    orchestrator.meeting(STEPS, "w", "PROJ-7b", HIST)
    assert [r["text"] for r in facts()].count(FACT["text"]) == 1


def test_at_most_five_facts_each_cut_to_500_characters(team: Team) -> None:
    seven = [
        {"text": " \n "},
        {"text": "y" * 900, "space": " ", "topic": ""},
        {"text": "fact\x07 1\n  on two lines", "space": "CI Jobs", "topic": "Slow Steps!"},
        *({"text": f"fact {i}"} for i in range(2, 6)),
    ]
    team.note_taker({"changes": [], "facts": seven})
    orchestrator.meeting(STEPS, "w", "PROJ-7", HIST)
    assert {r["text"]: (r["meta"]["space"], r["meta"]["topic"]) for r in facts()} == {
        "y" * 500: ("unfiled", "general"),
        "fact 1 on two lines": ("ci-jobs", "slow-steps"),
        "fact 2": ("unfiled", "general"),
        "fact 3": ("unfiled", "general"),
        "fact 4": ("unfiled", "general"),
    }, "the blank one dropped, the sixth past the cap"


def test_an_answer_without_facts_still_offers_its_playbook_changes(team: Team) -> None:
    rows, saved = pb.meeting_notes("w", "PROJ-7", [["dev", "x"]], "step 1 [dev]: x")
    assert [r["targets"] for r in rows] == [["hand-made"], ["log-checks"]], "the same changes as before"
    assert (saved, facts()) == ([], [])


def fits(schema: dict[str, Any], value: Any) -> bool:
    """value against the parts of JSON Schema CHANGES uses (type, required, properties, items), as claude's
    --json-schema holds an answer to it: the fakes answer in-process or never read the schema."""
    kind = schema.get("type")
    if kind == "string":
        return isinstance(value, str)
    if kind == "array":
        return isinstance(value, list) and all(fits(schema["items"], v) for v in value)
    if kind == "object":
        props = schema.get("properties", {})
        have = isinstance(value, dict) and all(k in value for k in schema.get("required", []))
        return have and all(fits(props[k], v) for k, v in value.items() if k in props)
    return True


def test_the_note_takers_schema_takes_an_answer_without_facts_or_with_bare_ones() -> None:
    assert fits(pb.CHANGES, FOUR_CHANGES), "an answer from before facts"
    assert fits(pb.CHANGES, {"changes": [], "facts": [{"text": "the orders table has 75M rows"}]}), "text alone"
    assert fits(pb.CHANGES, {"changes": [], "facts": [FACT]})
    assert not fits(pb.CHANGES, {"facts": [FACT]}), "changes stays required"
    assert not fits(pb.CHANGES, {"changes": [], "facts": [{"space": "database"}]}), "a fact needs its text"


# ---------- what an approved change may hold ----------


@pytest.mark.usefixtures("approved")
def test_a_rule_or_a_description_cannot_break_a_playbook(team: Team) -> None:
    team.note_taker(
        {
            "changes": [
                {"playbook": "hand-made", "rules": f"- keep it short {pb.MARK}", "reason": "r"},
                {"playbook": "odd", "description": "a\x00b", "rules": "- y", "reason": "r"},
            ]
        }
    )
    rows = pb.meeting_changes("w", "PROJ-9", [["dev", "x"]], "step 1 [dev]: x")
    assert pb.MARK not in rows[0]["rules"], "a rule or a description broke a playbook"
    assert rows[1]["description"] == "ab", "a rule or a description broke a playbook"
    assert all(pb.act("dismiss", r["id"])["ok"] for r in rows)


@pytest.mark.usefixtures("approved")
def test_reinstalling_or_rewriting_a_playbook_keeps_the_rules_a_person_approved() -> None:
    draft = paths.playbooks_dir() / "drafts" / "log-checks" / "SKILL.md"
    draft.parent.mkdir(parents=True, exist_ok=True)
    draft.write_text(f"---\nname: log-checks\ndescription: d\n---\nnew body\n\n{pb.MARK}\n")
    pb.change("drafts.json", {}, lambda d: d.update({"log-checks": {"status": "ready"}}))
    assert pb.act("install", "log-checks")["ok"]
    installed = skill("log-checks").read_text()
    assert "new body" in installed
    assert pb.learned_rules(installed) == ["- check the logs first", "- then the code"]
    pb.change(
        "proposals.json",
        [],
        lambda ps: ps.append(
            {
                "id": "pr-1",
                "action": "rewrite",
                "targets": ["log-checks"],
                "status": "open",
                "reason": "r",
                "text": "---\nname: log-checks\ndescription: d\n---\nshorter\n",
            }
        ),
    )
    assert pb.act("apply", "pr-1")["ok"]
    assert (
        skill("log-checks").read_text().endswith("## Learned from runs\n- check the logs first\n- then the code\n")
    ), "an install or a prune dropped rules a person approved"


# ---------- when a run meets ----------


@pytest.fixture
def specs(sandbox: Sandbox, team: Team, approved: None) -> Team:
    """The old self-check's workflows, each run on PROJ-8; the note-taker proposes a rule hand-made already has."""
    team.note_taker(AGAIN)
    for name, steps in [
        ("w", [DEV]),
        ("m", [DEV]),
        ("m2", [DEV, HUM, DEV]),
        ("m3", [DEV, HUM]),
        ("m4", [dict(DEV, name="polite")]),
        ("m5", [dict(DEV, name="gated")]),
        ("m6", [DEV, HUM]),
        ("m7", [DEV]),
        ("m8", [DEV, HUM]),
    ]:
        sandbox.spec(name, {"steps": steps})
    sandbox.spec("m9", {"steps": [DEV, REV], "loop": {"from": 1, "to": 2, "max": 2}})
    return team


def test_approved_rules_reach_the_workflows_next_steps_and_are_not_proposed_again(specs: Team) -> None:
    team = specs
    waiting = open_proposals()
    assert team.met_in("w")
    assert "- check the logs first\n- then the code" in team.heard[0], "approved rules reach the workflow's next steps"
    assert "- check the logs first" in team.notes[-1].split("Rules this team already has")[1], (
        "the note-taker isn't told the team's rules"
    )
    assert open_proposals() == waiting, "a rule the playbook has was proposed again"


def test_a_run_that_ends_with_an_agent_step_meets_without_another_workflows_rules(specs: Team) -> None:
    team = specs
    assert team.met_in("m"), "a run that ends with an agent step ends with the meeting"
    assert "Rules your team learned" not in team.heard[0], "another workflow's rules stay out of it"


def test_a_run_paused_mid_way_meets_at_its_real_end(specs: Team) -> None:
    team = specs
    assert not team.met_in("m2"), "a run paused mid-way meets at its real end, not at the pause"
    assert team.met_in("m2"), "a run paused mid-way meets at its real end, not at the pause"


def test_a_run_that_ends_with_a_human_step_meets_just_before_it_once(specs: Team) -> None:
    team = specs
    assert team.met_in("m3"), "a run that ends with a human step meets just before it"
    assert not team.met_in("m3"), "and only once"


def test_needs_your_review_is_not_a_gate_and_needs_you_is(specs: Team) -> None:
    team = specs
    assert team.met_in("m4"), "'needs your review' isn't a gate"
    assert not team.met_in("m5"), "and 'NEEDS YOU:' is"


@pytest.mark.parametrize("name", ["m6", "m7"])
def test_killed_mid_meeting_the_rerun_meets_again_without_redoing_a_step(specs: Team, name: str) -> None:
    team = specs
    team.kill.append(1)
    assert not team.met_in(name), name
    assert team.met_in(name), name
    assert not any(h.startswith("You are") for h in team.heard), name


def test_after_a_kill_the_rerun_still_stops_at_the_human_step(sandbox: Sandbox, specs: Team) -> None:
    team = specs
    team.kill.append(1)
    assert not team.met_in("m6")
    assert team.met_in("m6")
    assert json.loads((sandbox.data / "runs" / "m6__PROJ-8.state.json").read_text())["i"] == 2
    assert not team.met_in("m6"), "after a kill, the re-run still stops at the human step"


def test_an_agent_step_added_while_the_run_waited_gets_its_own_meeting(sandbox: Sandbox, specs: Team) -> None:
    team = specs
    assert team.met_in("m8")
    sandbox.spec("m8", {"steps": [DEV, HUM, REV]})
    assert team.met_in("m8"), "an agent step added while the run waited for a person gets its own meeting"


def test_the_meeting_hears_every_round_of_a_loop(specs: Team) -> None:
    team = specs
    assert team.met_in("m9")
    first_turn = next(h for h in team.heard if h.startswith("Team meeting"))
    assert first_turn.count("\n[rev] ") == 2, "the meeting hears every round of a loop: each reply is on the board"
