"""playbooks.py's building blocks: the state files, reading SKILL.md files, the 'Learned from runs' rules,
the live log of a claude job, and the one claude call every job makes."""

import datetime
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from ai_fact import paths
from ai_fact import playbooks as pb
from tests.conftest import Sandbox, script

# ---------- the state files ----------


def test_dump_then_load_and_a_missing_or_broken_file_reads_the_default() -> None:
    assert pb.load("drafts.json", {"default": 1}) == {"default": 1}
    pb.dump("drafts.json", {"a": [1, 2]})
    assert pb.load("drafts.json", {}) == {"a": [1, 2]}
    assert not list(paths.playbooks_dir().glob(".*.tmp")), "written whole-or-nothing through a tmp file"
    (paths.playbooks_dir() / "drafts.json").write_text("{half")
    assert pb.load("drafts.json", []) == []


def test_change_rewrites_the_file_and_returns_what_fn_returned() -> None:
    assert pb.change("proposals.json", [], lambda ps: ps.append({"id": "p1"}) or len(ps)) == 1
    assert pb.load("proposals.json", []) == [{"id": "p1"}]


def test_a_second_job_refuses_when_told_not_to_wait() -> None:
    with (
        pb.locked("job"),
        pytest.raises(SystemExit, match="discovery or pruning is already running"),
        pb.locked("job", wait=False),
    ):
        pass


def test_a_second_job_waits_for_the_first(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    held, waiting = threading.Event(), threading.Event()
    say = pb.log
    monkeypatch.setattr(pb, "log", lambda msg: (say(msg), waiting.set()))

    def first() -> None:
        with pb.locked("job"):
            held.set()
            waiting.wait(5)  # hold the job until the second one says it waits, however slow the machine

    th = threading.Thread(target=first)
    th.start()
    assert held.wait(5)
    with pb.locked("job"):
        pass
    th.join(5)
    assert waiting.is_set()
    assert "waiting for the other discovery or pruning run to finish" in capsys.readouterr().out


# ---------- skills on disk ----------


@pytest.mark.parametrize(
    ("name", "slug"),
    [
        ("Use Airflow not cron", "use-airflow-not-cron"),
        ("  --Log  Checks!! ", "log-checks"),
        ("", "playbook"),
        (None, "playbook"),
    ],
)
def test_slugify(name: str | None, slug: str) -> None:
    assert pb.slugify(name) == slug


def test_slugify_caps_the_length() -> None:
    assert pb.slugify("a" * 80) == "a" * 60


@pytest.mark.parametrize(
    ("text", "meta"),
    [
        ("---\nname: pr-watch\ndescription: Use when PRs pile up\n---\nbody", ("pr-watch", "Use when PRs pile up")),
        ("---\nname: 'q'\ndescription: \"quoted\"\n---\n", ("q", "quoted")),
        ("---\nname: b\ndescription: >-\n  two lines\n  folded\nother: x\n---\n", ("b", "two lines folded")),
        ("﻿---\nname: bom\ndescription: d\n---\n", ("bom", "d")),
        ("---\ndescription: d\n---\n", ("folder", "d")),
        ("---\nname: n\n---\n\n# Heading as the description\nmore\n", ("n", "Heading as the description")),
        ("# Just a markdown file\n", ("folder", "Just a markdown file")),
    ],
)
def test_skill_meta_reads_a_skill_like_claude_code(text: str, meta: tuple[str, str]) -> None:
    assert pb.skill_meta(text, "folder") == meta


def test_list_skills_finds_each_skill_md(hand_made: Path) -> None:
    other = paths.skills_dir() / "a-first" / "SKILL.md"
    other.parent.mkdir()
    other.write_text("no frontmatter\n")
    (paths.skills_dir() / "no-skill-md").mkdir()
    assert pb.list_skills() == [
        {"slug": "a-first", "name": "a-first", "description": "no frontmatter"},
        {"slug": "hand-made", "name": "hand-made", "description": "mine"},
    ]


def test_list_skills_leaves_out_a_skill_md_it_cannot_read(hand_made: Path) -> None:
    gone = paths.skills_dir() / "dangling" / "SKILL.md"
    gone.parent.mkdir()
    gone.symlink_to(paths.skills_dir() / "nowhere.md")
    loop = paths.skills_dir() / "loop" / "SKILL.md"
    loop.parent.mkdir()
    loop.symlink_to(loop)
    assert [x["slug"] for x in pb.list_skills()] == ["hand-made"], "one bad link never breaks the Playbooks pop-up"


def test_skill_owned_only_for_skills_this_app_made(sandbox: Sandbox, hand_made: Path) -> None:
    assert pb.skill_owned("not-there")
    assert not pb.skill_owned("hand-made")
    ours = paths.skills_dir() / "ours" / "SKILL.md"
    ours.parent.mkdir()
    ours.write_text(f"x\n{pb.MARK}\n")
    assert pb.skill_owned("ours")
    (paths.skills_dir() / "installed").mkdir()
    sandbox.spec("installed", {"kind": "playbook"})
    assert pb.skill_owned("installed"), "a run-spec Install wrote"
    (paths.skills_dir() / "external").mkdir()
    sandbox.spec("external", {"external": True})
    assert not pb.skill_owned("external")


def test_generated_skills_are_the_ones_install_or_the_glossary_rewrite(sandbox: Sandbox) -> None:
    assert pb.generated("team-terms")
    assert not pb.generated("w")
    sandbox.spec("w", {"kind": "workflow"})
    assert pb.generated("w")


def test_skill_text_drops_fences_takes_our_name_and_one_marker() -> None:
    raw = f"```markdown\n---\nname: whatever\ndescription: d\n---\nbody {pb.MARK}\nname: kept\n```"
    assert pb.skill_text(raw, "mine") == f"---\nname: mine\ndescription: d\n---\nbody \nname: kept\n\n{pb.MARK}\n"


def test_new_skill_quotes_its_description_safely() -> None:
    assert pb.new_skill("s", 'say "hi" \\ bye') == f"---\nname: s\ndescription: \"say 'hi' / bye\"\n---\n\n{pb.MARK}\n"


# ---------- 'Learned from runs' ----------


def test_with_rules_starts_the_section_at_the_end() -> None:
    assert pb.with_rules("---\nname: s\n---\nbody\n\n", "- a\n- b") == (
        "---\nname: s\n---\nbody\n\n## Learned from runs\n- a\n- b\n"
    )


def test_with_rules_adds_to_the_end_of_the_section_before_the_next_heading() -> None:
    text = "# S\n\n## Learned from runs\n- a\n\n## Done when\n- ok\n"
    assert pb.with_rules(text, "- a\n- b\n- b") == "# S\n\n## Learned from runs\n- a\n- b\n\n## Done when\n- ok\n"


def test_with_rules_keeps_the_text_when_nothing_is_new() -> None:
    text = "body\n\n## Learned from runs\n- a\n"
    assert pb.with_rules(text, "- a\n  \n") is text


def test_learned_rules_reads_only_that_section() -> None:
    text = "- not this\n## Learned from runs\n- a\n  - b\nnot a rule\n## Next\n- not this either\n"
    assert pb.learned_rules(text) == ["- a", "- b"]
    assert pb.learned_rules("no section\n- x\n") == []


def test_team_rules_are_what_a_person_approved_for_that_workflow_read_from_the_playbook_now() -> None:
    for slug, rules in (("b-skill", "- b1"), ("a-skill", "- a1\n- shared"), ("other", "- o1")):
        f = paths.skills_dir() / slug / "SKILL.md"
        f.parent.mkdir(parents=True)
        f.write_text(pb.with_rules("body\n", rules))
    pb.dump(
        "proposals.json",
        [
            {"targets": ["b-skill"], "wf": "w", "status": "applied"},
            {"targets": ["a-skill"], "wf": "w", "status": "applied"},
            {"targets": ["other"], "wf": "w", "status": "open"},
            {"targets": ["other"], "wf": "m", "status": "applied"},
            {"targets": ["gone"], "wf": "w", "status": "applied"},
        ],
    )
    assert pb.team_rules("w") == ["- a1", "- shared", "- b1"]
    (paths.skills_dir() / "a-skill" / "SKILL.md").write_text(pb.with_rules("body\n", "- edited by a person"))
    assert pb.team_rules("w") == ["- edited by a person", "- b1"], "an edit in the playbook wins"
    assert pb.team_rules("nobody") == []


# ---------- what the note-taker may offer ----------


@pytest.fixture
def note_taker(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The changes the note-taker answers with; the test fills the list."""
    changes: list[dict[str, Any]] = []
    monkeypatch.setattr(pb, "claude", lambda prompt, **kw: {"changes": changes})
    return changes


def test_changes_to_one_playbook_become_one_proposal(note_taker: list[dict[str, Any]]) -> None:
    note_taker += [
        {"playbook": "Log Checks", "rules": "- read the log", "reason": "dev hit it"},
        {"playbook": "log-checks", "rules": "* then the code\n\n", "reason": "rev hit it"},
    ]
    [row] = pb.meeting_changes("w", "PROJ-1", [["dev", "x"]])
    assert (row["targets"], row["rules"], row["reason"]) == (
        ["log-checks"],
        "- read the log\n- then the code",
        "dev hit it; rev hit it",
    )
    assert row["new"]
    assert row["description"] == "dev hit it"
    assert row["from"] == "w PROJ-1"
    assert row["diff"].startswith("--- \n+++ \n@@")
    assert "+- then the code" in row["diff"]


def test_a_change_with_no_rules_or_to_a_foreign_folder_is_not_offered(
    note_taker: list[dict[str, Any]], capsys: pytest.CaptureFixture[str]
) -> None:
    (paths.skills_dir() / "foreign").mkdir(parents=True)
    (paths.skills_dir() / "foreign" / "notes.txt").write_text("someone's")
    note_taker += [
        {"playbook": "empty", "rules": " - \n", "reason": "r"},
        {"playbook": "foreign", "rules": "- x", "reason": "r"},
    ]
    assert pb.meeting_changes("w", "", [["dev", "x"]]) == []
    out = capsys.readouterr().out
    assert "not offered, it has no rules: 'empty'" in out
    assert "not offered, that folder was made outside this app: 'foreign'" in out
    assert pb.load("proposals.json", []) == []


def test_approving_refuses_a_skill_install_writes_or_a_foreign_folder(sandbox: Sandbox) -> None:
    sandbox.spec("w", {"kind": "workflow"})
    assert pb.learn({"targets": ["w"]}) == "w is written by this app from a workflow or watcher: change it there"
    (paths.skills_dir() / "foreign").mkdir(parents=True)
    assert pb.learn({"targets": ["foreign"]}) == "~/.claude/skills/foreign/ holds files made outside this app"


# ---------- the live log of a job ----------


def ev(d: dict[str, Any]) -> str:
    return json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": d}}) + "\n"


STREAM = [
    json.dumps({"type": "system", "subtype": "thinking_tokens", "estimated_tokens": 1200}) + "\n",
    ev({"type": "text_delta", "text": "1. open the "}),
    ev({"type": "text_delta", "text": "DAG\n2. trig"}),
    ev({"type": "input_json_delta", "partial_json": '{"groups": [{"name": "use \\"Air'}),
    ev({"type": "input_json_delta", "partial_json": 'flow\\"", "ids": ["a1"], "covered_by": "", "pass": tr'}),
    ev({"type": "input_json_delta", "partial_json": "ue}]}"}),
    "not json: a warning\n",
    json.dumps({"type": "result", "structured_output": {"groups": []}, "total_cost_usd": 0.5}) + "\n",
]


@pytest.fixture
def streamed(capsys: pytest.CaptureFixture[str]) -> tuple[Any, list[str], str]:
    """read_stream over STREAM: the result event, the lines that weren't JSON, and what it printed."""
    res, raw = pb.read_stream(STREAM, "t")
    return res, raw, capsys.readouterr().out


def test_the_live_log_returns_the_result_and_the_lines_that_were_not_json(streamed: tuple[Any, list[str], str]) -> None:
    res, raw, _ = streamed
    assert res["total_cost_usd"] == 0.5, res
    assert raw == ["not json: a warning\n"], raw


@pytest.mark.parametrize(
    "want",
    [
        "[t] thinking (about 1,200 tokens so far)",
        "[t] 1. open the DAG\n",
        "[t] 2. trig\n",
        '[t] name: use "Airflow"\n',
        "[t] pass: true\n",
        "[t] not json: a warning",
        "[t] finished in",
    ],
)
def test_the_live_log_prints_text_line_by_line_and_each_field_once_complete(
    streamed: tuple[Any, list[str], str], want: str
) -> None:
    out = streamed[2]
    assert want in out, (want, out)


def test_the_live_log_prints_each_field_once_and_skips_lists_and_empty_ones(
    streamed: tuple[Any, list[str], str],
) -> None:
    out = streamed[2]
    assert out.count("name:") == 1, out
    assert "ids" not in out, out
    assert "covered_by" not in out, out


def test_thinking_is_shown_once_per_thousand_tokens(capsys: pytest.CaptureFixture[str]) -> None:
    think = [json.dumps({"subtype": "thinking_tokens", "estimated_tokens": n}) + "\n" for n in (1000, 1500, 2100)]
    assert pb.read_stream(think, "t") == (None, [])
    out = capsys.readouterr().out
    assert out == "  [t] thinking (about 1,000 tokens so far)\n  [t] thinking (about 2,100 tokens so far)\n"


# ---------- the one claude call ----------


def test_a_job_asks_claude_on_stdin_and_gets_its_structured_answer(
    sandbox: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    assert pb.claude("Write 4 cases", system=pb.ONLY_JSON, schema=pb.CASES, tag="cases") == {
        "cases": [{"request": f"ship it {i}", "must": "trigger the Airflow DAG"} for i in range(4)]
    }
    [call] = sandbox.claude_calls()
    assert call["stdin"] == "Write 4 cases"
    assert call["argv"][call["argv"].index("--json-schema") + 1] == json.dumps(pb.CASES)
    assert call["argv"][call["argv"].index("--system-prompt") + 1] == pb.ONLY_JSON
    assert "  [cases] asking Claude (opus)\n" in capsys.readouterr().out


def test_a_job_without_a_schema_gets_the_text_answer(sandbox: Sandbox) -> None:
    assert pb.claude("plan it", playbook="the playbook") == "1. trigger the Airflow DAG"
    assert sandbox.claude_calls()[0]["argv"][-1].endswith("follow it.\n\nthe playbook")


def test_a_claude_that_fails_raises_what_it_printed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")
    with pytest.raises(RuntimeError, match=r"^error: session gone$"):
        pb.claude("x", schema=pb.CASES)


def test_an_error_result_raises_its_message(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    result = json.dumps({"type": "result", "is_error": True, "result": "overloaded", "total_cost_usd": 0.25})
    monkeypatch.setenv("AI_FACT_CLAUDE", str(script(sandbox.bin / "claude-error", f"cat >/dev/null\necho '{result}'")))
    monkeypatch.setattr(pb, "COST", [0.0])
    with pytest.raises(RuntimeError, match=r"^overloaded$"):
        pb.claude("x")
    assert pb.COST == [0.25], "a failed call still costs"


def test_a_claude_that_answers_nothing_raises_its_exit_code(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_FACT_CLAUDE", str(script(sandbox.bin / "claude-silent", "exit 3")))
    with pytest.raises(RuntimeError, match=r"^claude exited with code 3 and no answer$"):
        pb.claude("x")


def test_a_claude_that_quits_before_reading_its_prompt_says_how_it_ended(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AI_FACT_CLAUDE", str(script(sandbox.bin / "claude-quits", "exit 4")))
    with pytest.raises(RuntimeError, match=r"^claude exited with code 4 and no answer$"):
        pb.claude("x" * 2_000_000)  # far past a pipe's buffer: the write hits the closed pipe


@pytest.mark.parametrize("content", [None, [], [{"type": "tool_result", "content": "x"}], [{"type": "text"}, "y"]])
def test_only_text_a_person_typed_counts(content: Any) -> None:
    assert pb.typed(content) == ""


def test_a_message_in_text_blocks_is_read_as_one_line() -> None:
    blocks = [{"type": "text", "text": "no,  you used"}, {"type": "text", "text": "the cron\nagain"}]
    assert pb.typed(blocks) == "no, you used the cron again"


# ---------- the command ----------


USAGE = "usage: ai-fact playbooks discover | prune | search <words...> | read [<factory> <KEY or -> <step>] <slug>"


@pytest.mark.parametrize(
    "argv", [[], ["bogus"], ["read"], ["read", "a", "b"], ["read", "a", "b", "c"], ["read", *"abcde"], ["search"]]
)
def test_the_command_needs_a_job(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as e:
        pb.main(argv)
    assert e.value.code == USAGE


def playbook(slug: str, description: str) -> Path:
    f = paths.skills_dir() / slug / "SKILL.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f"---\nname: {slug}\ndescription: {description}\n---\n1. do it\n")
    return f


def test_search_prints_the_best_10_a_line_each_slug_name_and_the_start_of_the_description(
    capsys: pytest.CaptureFixture[str],
) -> None:
    for i in range(12):
        playbook(f"deploy-{i:02}", f"deploys service {i} " + "x" * 200)
    playbook("cron-fix", "moves a cron job")
    pb.main(["search", "deploy", "the", "service"])
    lines = capsys.readouterr().out.splitlines()
    assert lines == [f"deploy-{i:02}\tdeploy-{i:02}\t" + f"deploys service {i} {'x' * 200}"[:150] for i in range(10)]


def test_search_that_nothing_fits_says_so_in_one_line_and_exits_0(capsys: pytest.CaptureFixture[str]) -> None:
    playbook("deploy-check", "checks a release")
    pb.main(["search", "translate", "the", "menus"])
    pb.main(["search", "do", "it", "with", "this"])
    assert capsys.readouterr().out == "no playbook fits those words\n" * 2


def reads() -> list[dict[str, Any]]:
    f = paths.logs_dir() / "playbook-reads.jsonl"
    return [json.loads(ln) for ln in f.read_text().splitlines()] if f.exists() else []


def test_a_steps_read_prints_the_playbook_and_records_it_and_a_persons_read_records_nothing(
    sandbox: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    f = playbook("deploy-check", "checks a release")
    sandbox.spec("ship", {"steps": [{"who": "a1", "name": "dev", "do": "build"}, {"who": "a2", "name": "rev"}]})
    pb.main(["read", "ship", "PROJ-8", "2", "deploy-check"])
    assert capsys.readouterr().out == f.read_text()
    [line] = reads()
    assert line | {"at": ""} == {
        "at": "",
        "factory": "ship",
        "key": "PROJ-8",
        "step": 2,
        "who": "rev",
        "playbook": "deploy-check",
    }
    assert datetime.datetime.fromisoformat(line["at"]).tzinfo is not None
    pb.main(["read", "deploy-check"])
    assert capsys.readouterr().out == f.read_text()
    assert len(reads()) == 1, "a person's read records nothing"
    pb.main(["read", "../ship", "-", "1", "deploy-check"])  # cleaned as the board cleans them: no ticket
    assert reads()[-1] | {"at": ""} == line | {"key": "", "step": 1, "who": "dev", "at": ""}


def test_a_read_that_cannot_be_recorded_still_prints_the_playbook(capsys: pytest.CaptureFixture[str]) -> None:
    f = playbook("deploy-check", "checks a release")
    paths.logs_dir().parent.mkdir(parents=True, exist_ok=True)
    paths.logs_dir().write_text("a file where the logs folder goes")
    pb.main(["read", "ship", "PROJ-8", "1", "deploy-check"])
    out = capsys.readouterr()
    assert out.out == f.read_text()
    assert out.err.startswith("(could not record this read: ")
    assert len(out.err.splitlines()) == 1


@pytest.mark.parametrize(
    ("argv", "said"),
    [
        (["read", "ship", "PROJ-8", "two", "deploy-check"], "step must be a number"),
        (["read", "ship", "PROJ-8", "1", "nope"], "no playbook nope in the library"),
    ],
)
def test_a_steps_read_of_a_bad_step_or_an_unknown_playbook_says_so_and_records_nothing(
    argv: list[str], said: str, capsys: pytest.CaptureFixture[str]
) -> None:
    playbook("deploy-check", "checks a release")
    with pytest.raises(SystemExit) as e:
        pb.main(argv)
    assert (e.value.code, capsys.readouterr().out, reads()) == (said, "", [])


def test_a_job_whose_claude_fails_stops_with_one_line(monkeypatch: pytest.MonkeyPatch) -> None:
    def fails() -> None:
        raise RuntimeError("claude exited with code 1 and no answer")

    monkeypatch.setattr(pb, "prune", fails)
    with pytest.raises(SystemExit) as e:
        pb.main(["prune"])
    assert e.value.code == "stopped: claude exited with code 1 and no answer"
