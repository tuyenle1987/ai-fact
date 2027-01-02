"""The one-line rules discovery offers, where Apply puts one (a playbook's 'Learned from runs', or this app's block in
~/.claude/CLAUDE.md), and how often a mistake is seen again after its fix.

Claude answers in-process (tests/fakes/jobs.py). This machine's time zone is pinned to Asia/Tokyo (UTC+9)."""

import datetime
import errno
import hashlib
import os
import re
import resource
import signal
import stat
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from ai_fact import paths
from ai_fact import playbooks as pb
from tests.conftest import Sandbox
from tests.fakes.jobs import JobClaude, moments, stuck

pytestmark = pytest.mark.usefixtures("tokyo")

EVERY = "every task"
RULE = "Read the run log before the code."
OTHER = "Say which file you changed."
EXAMPLE = "The agent guessed why a step failed, and the person said: read the log first."
START, END = "<!-- ai-fact lessons: start -->", "<!-- ai-fact lessons: end -->"
HEADING = "## Lessons from your sessions (ai-fact)"
DAY1, DAY2 = "2099-01-01T01:00:00Z", "2099-01-02T01:00:00Z"  # 10:00 in Tokyo on Jan 1 and on Jan 2
DAY4, DAY5 = "2099-01-04T01:00:00Z", "2099-01-05T01:00:00Z"  # and on Jan 4 and Jan 5: after in_use() applied a rule
REFUSED_BROKEN = (
    "~/.claude/CLAUDE.md has a broken ai-fact lessons block (a marker is missing, doubled or out of order), "
    "so nothing was changed: fix its markers by hand"
)
REFUSED_READ_ONLY = "~/.claude/CLAUDE.md is read-only, so nothing was changed: make it writable, then try again"
REFUSED_LOOP = "~/.claude/CLAUDE.md is a link that loops back to itself, so nothing was changed: point it at a file"


def two_days() -> None:
    """Two open pushbacks a day apart: a cause that recurs."""
    pb.dump("moments.json", [stuck("m1", DAY1), stuck("m2", DAY2)])


def answers(monkeypatch: pytest.MonkeyPatch, *groups: dict[str, Any]) -> JobClaude:
    """The grouping call answers with these groups."""
    fake = JobClaude(lambda ms: [dict(g) for g in groups])
    monkeypatch.setattr(pb, "claude", fake)
    return fake


def rule_group(where: str = EVERY, text: str = RULE, **kw: Any) -> dict[str, Any]:
    return {
        "name": "read the log",
        "kind": "rule",
        "stuck": "guesses why a step failed",
        "ids": ["m1", "m2"],
        "rule": text,
        "example": EXAMPLE,
        "where": where,
        **kw,
    }


def ours(slug: str, body: str = "## Steps\n1. Tag it.\n2. Ship it.\n") -> Path:
    """An installed playbook this app made: its SKILL.md carries the marker."""
    f = paths.skills_dir() / slug / "SKILL.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f"---\nname: {slug}\ndescription: ship a release\n---\n{body}\n{pb.MARK}\n")
    return f


def rules() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = pb.load("rules.json", [])
    return found


def waiting(rid: str = "r1", text: str = RULE, where: str = EVERY, **kw: Any) -> dict[str, Any]:
    """A rule in rules.json as discovery writes one: waiting for a person, unless kw says otherwise."""
    r = {
        "id": rid,
        "rule": text,
        "example": EXAMPLE,
        "where": where,
        "ids": ["m1", "m2"],
        "days": 2,
        "status": "proposed",
        "at": "2099-01-02T01:00:00Z",
        "applied_at": None,
        "again": [],
        **kw,
    }
    pb.change("rules.json", [], lambda rs: rs.append(r))
    return r


def in_use(rid: str, text: str = RULE, where: str = EVERY) -> dict[str, Any]:
    return waiting(rid, text, where, status="applied", applied_at="2099-01-03T03:00:00Z")  # 12:00 on Jan 3 in Tokyo


def claude_md() -> Path:
    return paths.claude_dir() / "CLAUDE.md"


def mine(data: bytes) -> None:
    """The person's own ~/.claude/CLAUDE.md."""
    claude_md().parent.mkdir(parents=True, exist_ok=True)
    claude_md().write_bytes(data)


def block(*lines: str) -> bytes:
    """This app's block in CLAUDE.md, up to the end of its end marker."""
    return "\n".join([START, HEADING, *(f"- {x}" for x in lines), END]).encode()


def backups(sandbox: Sandbox) -> list[bytes]:
    """What the backups folder in the data dir holds, oldest first."""
    d = sandbox.data / "backups"
    return [f.read_bytes() for f in sorted(d.iterdir())] if d.exists() else []


def statuses() -> list[str]:
    return [m["status"] for m in moments()]


# ---------- what discovery offers ----------


def test_grouping_is_told_the_playbooks_this_app_made_and_the_rules_in_use(
    monkeypatch: pytest.MonkeyPatch, sandbox: Sandbox, hand_made: Path
) -> None:
    ours("deploy-steps")
    ours("nightly-report")
    sandbox.spec("nightly-report", {"kind": "workflow"})  # this app rewrites it on each Install: no rule can stay there
    in_use("r1")
    waiting("r2", OTHER)  # still waiting: not in use
    two_days()
    fake = answers(monkeypatch)
    pb.discover()
    [prompt] = fake.prompts
    made = prompt.split("Playbooks this app made (slug: when to use it):\n", 1)[1].split("\n\n", 1)[0]
    assert made == "- deploy-steps: ship a release"
    used = prompt.split("Applied rules (id: rule):\n", 1)[1].split("\n\n", 1)[0]
    assert used == f"- r1: {RULE}"
    for said in (
        '"every task" is only for a lesson that can go wrong on any kind of work',
        "a lesson for one kind of job goes to that job's playbook",
        "if no installed playbook this app made fits a one-job lesson, use kind playbook",
        "repeat_of",
    ):
        assert said in prompt, said
    group = pb.GROUPS["properties"]["groups"]["items"]
    assert group["properties"]["kind"]["enum"] == ["playbook", "term", "rule"]
    assert {"rule", "example", "where", "repeat_of"} <= set(group["properties"])


def test_a_rule_for_every_task_waits_in_rules_json_with_where_it_goes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    two_days()
    answers(monkeypatch, rule_group())
    pb.discover()
    [r] = rules()
    assert {k: r[k] for k in ("rule", "example", "where", "ids", "days", "status", "applied_at", "again")} == {
        "rule": RULE,
        "example": EXAMPLE,
        "where": EVERY,
        "ids": ["m1", "m2"],
        "days": 2,
        "status": "proposed",
        "applied_at": None,
        "again": [],
    }
    assert r["id"]
    assert r["at"]
    assert statuses() == [f"rule:{r['id']}"] * 2
    assert pb.summary()["rules"] == [r]
    assert pb.summary()["drafts"] == []
    assert f"rule for every task (2x on 2 days): {RULE}" in capsys.readouterr().out
    assert not claude_md().exists(), "nothing is written before Apply"


def test_a_rule_for_a_playbook_this_app_made_waits_with_that_playbook(monkeypatch: pytest.MonkeyPatch) -> None:
    f = ours("deploy-steps")
    two_days()
    answers(monkeypatch, rule_group("deploy-steps", "Tag the release before you ship it."))
    pb.discover()
    [r] = rules()
    assert (r["where"], r["rule"], r["status"]) == ("deploy-steps", "Tag the release before you ship it.", "proposed")
    assert r["base"] == hashlib.sha256(f.read_text().encode()).hexdigest(), "the playbook as it was when offered"
    assert "Tag the release" not in f.read_text(), "nothing is written before Apply"


@pytest.mark.parametrize(
    ("where", "why"),
    [
        ("hand-made", "hand-made is not a playbook this app made"),
        ("gone-one", "gone-one is not installed"),
        ("nightly-report", "this app writes nightly-report from a workflow or watcher"),
        ("", "it names no playbook"),
    ],
)
def test_a_rule_for_a_playbook_this_app_did_not_make_or_one_that_is_gone_is_not_offered(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    sandbox: Sandbox,
    hand_made: Path,
    where: str,
    why: str,
) -> None:
    ours("nightly-report")
    sandbox.spec("nightly-report", {"kind": "workflow"})
    two_days()
    answers(monkeypatch, rule_group(where))
    pb.discover()
    assert rules() == []
    assert statuses() == ["open", "open"], "its moments wait for a later run"
    said = [ln for ln in capsys.readouterr().out.splitlines() if RULE in ln]
    assert said == [f"not offered, {why}: {RULE}"]


def test_a_rule_group_with_no_rule_in_it_is_not_offered(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    two_days()
    answers(monkeypatch, rule_group(text=" \n "))
    pb.discover()
    assert rules() == []
    assert statuses() == ["open", "open"]
    assert "not offered, it has no rule: read the log" in capsys.readouterr().out.splitlines()


@pytest.mark.parametrize(
    ("already", "why"),
    [("waiting", "it is waiting or in use already"), ("in the playbook", "deploy-steps has it already")],
)
def test_a_rule_waiting_or_already_in_its_playbook_is_not_offered_again(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], already: str, why: str
) -> None:
    f = ours("deploy-steps", f"## Steps\n1. Ship it.\n\n{pb.LEARNED}\n- {RULE}\n")
    if already == "waiting":
        waiting("r0")
    before, text = rules(), f.read_text()
    two_days()
    answers(monkeypatch, rule_group("deploy-steps" if already == "in the playbook" else EVERY))
    pb.discover()
    assert rules() == before
    assert f.read_text() == text
    assert statuses() == ["open", "open"]
    assert [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("not offered")] == [
        f"not offered, {why}: {RULE}"
    ]


@pytest.mark.parametrize("where", [EVERY, "deploy-steps", "gone-one"])
def test_a_rule_written_again_with_the_line_of_a_rule_in_use_counts_as_that_rules_mistake_seen_again(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], where: str
) -> None:
    """Its line in other case and spacing, as rules are compared, and wherever the group says it goes."""
    ours("deploy-steps")
    in_use("r1")  # applied at 12:00 on Jan 3 in Tokyo
    pb.dump("moments.json", [stuck("m1", DAY2), stuck("m2", DAY4), stuck("m3", DAY5)])  # the first from before it
    answers(monkeypatch, rule_group(where, f"  {RULE.upper()}\n", ids=["m1", "m2", "m3"]))
    pb.discover()
    [r] = rules()
    assert r["again"] == ["2099-01-04", "2099-01-05"]
    assert statuses() == ["again:r1"] * 3, "none is left open or offered"
    out = capsys.readouterr().out
    assert f"seen again 2x since it was applied: {RULE}" in out.splitlines()
    assert "not offered" not in out
    assert pb.summary()["rules_in_use"][0]["again"] == ["2099-01-04", "2099-01-05"]
    assert pb.summary()["rules"] == []


INVISIBLE = "\u200b\u200d\u200e\u202e\u2066\u00ad\ufeff\U000e0041\U000e007f"  # zero-width, direction marks, tags


@pytest.mark.parametrize("where", [EVERY, "deploy-steps"])
def test_a_rules_line_and_example_are_offered_with_no_invisible_character_so_what_is_approved_is_written(
    monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    f = ours("deploy-steps")
    two_days()
    hidden = f"Read{INVISIBLE[:4]} the run log{INVISIBLE[4:]} before the code.{INVISIBLE}"
    answers(monkeypatch, rule_group(where, hidden, example=f"{INVISIBLE}{EXAMPLE}"))
    pb.discover()
    [r] = rules()
    assert (r["rule"], r["example"]) == (RULE, EXAMPLE)
    assert [c for c in INVISIBLE if unicodedata.category(c) != "Cf"] == [], "each is a format character (Cf)"
    assert pb.act("apply-rule", r["id"]) == {"ok": True}
    if where == EVERY:
        assert claude_md().read_bytes() == block(RULE) + b"\n"
    else:
        assert pb.learned_rules(f.read_text()) == [f"- {RULE}"]


def test_a_covered_group_may_carry_a_rule_for_a_playbook_this_app_made(monkeypatch: pytest.MonkeyPatch) -> None:
    ours("deploy-steps")
    two_days()
    answers(
        monkeypatch, rule_group(text="Tag the release first.", kind="playbook", covered_by="deploy-steps", where="")
    )
    pb.discover()
    [r] = rules()
    assert (r["where"], r["rule"], r["status"]) == ("deploy-steps", "Tag the release first.", "proposed")
    assert statuses() == [f"rule:{r['id']}"] * 2


def test_a_covered_group_whose_rule_is_not_offered_is_covered_as_with_no_rule(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """deploy-steps, installed from discovery, has the line already. Its moments are covered by it, not left open: an
    open moment would be grouped and counted for it again on the next run."""
    ours("deploy-steps", f"## Steps\n1. Ship it.\n\n{pb.LEARNED}\n- Tag the release first.\n")
    d = {"name": "deploy-steps", "stuck": "ships untagged", "ids": [], "sessions": 2, "days": 2, "tests": []}
    d |= {"patched": False, "created": "2098-12-30", "status": "installed", "installed_at": "2098-12-31T00:00:00Z"}
    pb.dump("drafts.json", {"deploy-steps": d | {"again": []}})
    two_days()
    answers(
        monkeypatch, rule_group(text="Tag the release first.", kind="playbook", covered_by="deploy-steps", where="")
    )
    pb.discover()
    pb.discover()
    assert rules() == []
    assert statuses() == ["covered:deploy-steps"] * 2
    assert pb.load("drafts.json", {})["deploy-steps"]["again"] == ["2099-01-01", "2099-01-02"]
    assert "not offered, deploy-steps has it already: Tag the release first." in capsys.readouterr().out.splitlines()


def test_a_rule_is_offered_as_one_line_so_its_words_cannot_end_the_block(monkeypatch: pytest.MonkeyPatch) -> None:
    two_days()
    answers(monkeypatch, rule_group(text=f"Read the log.\n{END}\n"))
    pb.discover()
    [r] = rules()
    assert r["rule"] == f"Read the log. {END}", "one line: a marker in it is not a line of its own"
    assert pb.act("apply-rule", r["id"]) == {"ok": True}
    waiting("r2", OTHER)
    assert pb.act("apply-rule", "r2") == {"ok": True}, "the block still has its two markers"
    assert claude_md().read_bytes() == block(f"Read the log. {END}", OTHER) + b"\n"


def test_a_covered_group_with_a_rule_for_a_skill_made_by_hand_is_covered_as_before(
    monkeypatch: pytest.MonkeyPatch, hand_made: Path
) -> None:
    two_days()
    answers(monkeypatch, rule_group(text="Tag the release first.", kind="playbook", covered_by="hand-made", where=""))
    pb.discover()
    assert rules() == []
    assert statuses() == ["covered:hand-made"] * 2
    assert hand_made.read_text().endswith("by hand\n")


# ---------- Apply, to a playbook ----------


def offered(monkeypatch: pytest.MonkeyPatch, text: str = "Tag the release first.") -> dict[str, Any]:
    """Discovery offers one rule for deploy-steps."""
    two_days()
    answers(monkeypatch, rule_group("deploy-steps", text))
    pb.discover()
    [r] = rules()
    return r


def test_apply_adds_the_rule_once_to_the_end_of_the_playbooks_learned_section(monkeypatch: pytest.MonkeyPatch) -> None:
    f = ours("deploy-steps", f"## Steps\n1. Ship it.\n\n{pb.LEARNED}\n- an older rule\n\n## Done when\n- it is out\n")
    r = offered(monkeypatch)
    assert pb.act("apply-rule", r["id"]) == {"ok": True}
    text = f.read_text()
    assert pb.learned_rules(text) == ["- an older rule", "- Tag the release first."]
    assert text.count("Tag the release first.") == 1
    assert text.endswith(f"## Done when\n- it is out\n\n{pb.MARK}\n")
    [r] = rules()
    assert r["status"] == "applied"
    assert r["applied_at"]
    assert pb.act("apply-rule", r["id"]) == {"ok": False, "error": "no such rule"}, "a rule applies once"
    assert pb.summary()["rules"] == []
    assert [x["id"] for x in pb.summary()["rules_in_use"]] == [r["id"]]
    assert not claude_md().exists()
    waiting("r-every")
    assert pb.act("apply-rule", "r-every") == {"ok": True}
    assert claude_md().read_bytes() == block(RULE) + b"\n", "a playbook's rule stays out of CLAUDE.md"


def test_apply_is_refused_and_writes_nothing_when_the_playbook_changed_after_the_rule_was_offered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    f = ours("deploy-steps")
    r = offered(monkeypatch)
    f.write_text(f.read_text() + "a line a person added\n")
    edited = f.read_text()
    assert pb.act("apply-rule", r["id"]) == {
        "ok": False,
        "error": "deploy-steps changed after this discovery run, so this isn't the change shown here. "
        "Dismiss it: a later discovery run can propose it again",
    }
    assert f.read_text() == edited
    assert rules()[0]["status"] == "proposed"


def test_two_rules_offered_for_one_playbook_both_apply_one_after_the_other(monkeypatch: pytest.MonkeyPatch) -> None:
    f = ours("deploy-steps")
    pb.dump("moments.json", [stuck("m1", DAY1), stuck("m2", DAY2), stuck("m3", DAY1), stuck("m4", DAY2)])
    smoke = rule_group("deploy-steps", "Run the smoke test after deploy.", name="smoke test", ids=["m3", "m4"])
    answers(monkeypatch, rule_group("deploy-steps", "Tag the release first."), smoke)
    pb.discover()
    first, second = rules()
    assert pb.act("apply-rule", first["id"]) == {"ok": True}
    assert pb.act("apply-rule", second["id"]) == {"ok": True}, "the first Apply is not a change made elsewhere"
    assert pb.learned_rules(f.read_text()) == ["- Tag the release first.", "- Run the smoke test after deploy."]
    assert [r["status"] for r in rules()] == ["applied", "applied"]


def test_a_rule_offered_before_a_hand_edit_stays_refused_after_another_rule_applies() -> None:
    f = ours("deploy-steps")
    waiting("r-old", "Tag the release first.", "deploy-steps", base=hashlib.sha256(f.read_text().encode()).hexdigest())
    f.write_text(f.read_text() + "a line a person added\n")
    edited = hashlib.sha256(f.read_text().encode()).hexdigest()
    waiting("r-new", "Run the smoke test after deploy.", "deploy-steps", base=edited)
    assert pb.act("apply-rule", "r-new") == {"ok": True}
    assert pb.act("apply-rule", "r-old") == {
        "ok": False,
        "error": "deploy-steps changed after this discovery run, so this isn't the change shown here. "
        "Dismiss it: a later discovery run can propose it again",
    }
    assert pb.learned_rules(f.read_text()) == ["- Run the smoke test after deploy."]


@pytest.mark.parametrize("lost", ["its marker", "the whole playbook"])
def test_apply_is_refused_and_writes_nothing_when_the_playbook_is_no_longer_one_this_app_made(lost: str) -> None:
    f = ours("deploy-steps")
    if lost == "its marker":
        f.write_text(f.read_text().replace(pb.MARK, ""))  # a person took it over
    else:
        f.unlink()
        f.parent.rmdir()
    now = f.read_text() if f.exists() else ""
    waiting("r1", "Tag the release first.", "deploy-steps", base=hashlib.sha256(now.encode()).hexdigest())
    assert pb.act("apply-rule", "r1") == {
        "ok": False,
        "error": "deploy-steps is gone, or is no longer a playbook this app made, so the rule was not added",
    }
    assert (f.read_text() if f.exists() else "") == now
    assert f.parent.exists() == (lost == "its marker"), "no playbook is made for it"
    assert rules()[0]["status"] == "proposed"


def test_dismiss_hides_a_waiting_rule_and_each_click_needs_a_rule_in_the_right_state() -> None:
    waiting("r1")
    in_use("r2", "Tag the release first.", "deploy-steps")
    assert pb.act("dismiss-rule", "r1") == {"ok": True}
    assert rules()[0]["status"] == "dismissed"
    assert pb.summary()["rules"] == []
    for action, rid in (
        ("apply-rule", "r1"),
        ("dismiss-rule", "r1"),
        ("remove-rule", "r1"),
        ("remove-rule", "r2"),  # a playbook's rule: its line is in that playbook, not in CLAUDE.md
        ("apply-rule", "nope"),
    ):
        assert pb.act(action, rid) == {"ok": False, "error": "no such rule"}, (action, rid)
    assert not claude_md().exists()


# ---------- Apply, for every task: this app's block in ~/.claude/CLAUDE.md ----------


def test_apply_for_every_task_creates_claude_md_holding_only_the_block(sandbox: Sandbox) -> None:
    assert claude_md() == sandbox.home / ".claude" / "CLAUDE.md", "the sandbox's, never the real HOME's"
    waiting("r1")
    assert pb.act("apply-rule", "r1") == {"ok": True}
    assert claude_md().read_bytes() == block(RULE) + b"\n"
    assert backups(sandbox) == [], "there was no file to copy"
    [r] = rules()
    assert r["status"] == "applied"
    assert r["applied_at"]


MINE = b"# My notes\r\nKeep replies short. \xff\n\n  indented, and no newline at the end"


def test_apply_appends_the_block_after_the_persons_text_and_never_changes_a_byte_of_it(sandbox: Sandbox) -> None:
    mine(MINE)
    claude_md().chmod(0o600)
    waiting("r1")
    waiting("r2", OTHER)
    assert pb.act("apply-rule", "r1") == {"ok": True}
    assert claude_md().read_bytes() == MINE + b"\n\n" + block(RULE) + b"\n", "a newline, one blank line, the block"
    assert pb.act("apply-rule", "r2") == {"ok": True}
    both = MINE + b"\n\n" + block(RULE, OTHER) + b"\n"
    assert claude_md().read_bytes() == both
    assert pb.write_lessons(rules()) is None
    assert claude_md().read_bytes() == both, "writing again gives the same bytes"
    assert len(backups(sandbox)) == 2, "and is no write at all"
    assert stat.S_IMODE(claude_md().stat().st_mode) == 0o600, "the file keeps its mode"
    assert sorted(p.name for p in claude_md().parent.iterdir()) == ["CLAUDE.md"], "no temp file is left"


def test_a_reader_that_opened_claude_md_before_a_write_reads_the_old_file_whole() -> None:
    """Claude Code may read the file while Apply writes it: the new file takes the old one's place in one step."""
    mine(b"mine\n")
    waiting("r1")
    with claude_md().open("rb") as reader:
        assert pb.act("apply-rule", "r1") == {"ok": True}
        assert reader.read() == b"mine\n"
    assert claude_md().read_bytes() == b"mine\n\n" + block(RULE) + b"\n"


def test_a_write_that_fails_part_way_leaves_the_old_claude_md_whole_and_says_so_plainly(sandbox: Sandbox) -> None:
    """A disk that fills up mid-write: a write by this process that grows a file past 64 bytes fails."""
    mine(b"mine\n")
    waiting("r1")
    limit = resource.getrlimit(resource.RLIMIT_FSIZE)
    sig = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)  # the write's error, not the signal that ends the process
    resource.setrlimit(resource.RLIMIT_FSIZE, (64, limit[1]))
    try:
        said = pb.act("apply-rule", "r1")
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, limit)
        signal.signal(signal.SIGXFSZ, sig)
    assert os.strerror(errno.EFBIG) == "File too large"
    assert said == {
        "ok": False,
        "error": "~/.claude/CLAUDE.md could not be written (file too large), so nothing was changed",
    }
    assert claude_md().read_bytes() == b"mine\n"
    assert sorted(p.name for p in claude_md().parent.iterdir()) == ["CLAUDE.md"], "its temp file is removed"
    assert backups(sandbox) == [b"mine\n"], "made before the write began"
    assert rules()[0]["status"] == "proposed"


@pytest.mark.parametrize("linked", [False, True], ids=["the file", "a link's target"])
def test_a_read_only_claude_md_is_refused_with_nothing_written_and_no_backup(
    sandbox: Sandbox, tmp_path: Path, linked: bool
) -> None:
    f = tmp_path / "dotfiles" / "CLAUDE.md" if linked else claude_md()
    f.parent.mkdir(parents=True)
    f.write_bytes(b"mine\n")
    if linked:
        claude_md().parent.mkdir(parents=True)
        claude_md().symlink_to(f)
    f.chmod(0o444)
    waiting("r1")
    assert pb.act("apply-rule", "r1") == {"ok": False, "error": REFUSED_READ_ONLY}
    assert f.read_bytes() == b"mine\n"
    assert stat.S_IMODE(f.stat().st_mode) == 0o444
    assert claude_md().is_symlink() is linked
    assert sorted(p.name for p in f.parent.iterdir()) == ["CLAUDE.md"]
    assert backups(sandbox) == []
    assert rules()[0]["status"] == "proposed"


def test_a_remove_from_a_claude_md_made_read_only_is_refused_and_the_rule_stays_in_use(sandbox: Sandbox) -> None:
    mine(b"mine\n")
    waiting("r1")
    assert pb.act("apply-rule", "r1") == {"ok": True}
    text = claude_md().read_bytes()
    claude_md().chmod(0o444)
    assert pb.act("remove-rule", "r1") == {"ok": False, "error": REFUSED_READ_ONLY}
    assert claude_md().read_bytes() == text
    assert sorted(p.name for p in claude_md().parent.iterdir()) == ["CLAUDE.md"]
    assert backups(sandbox) == [b"mine\n"], "the Apply's, and none for the refused Remove"
    assert rules()[0]["status"] == "applied"


@pytest.mark.parametrize("loop", ["to itself", "through a second link"])
def test_a_claude_md_link_that_loops_is_refused_and_stays_the_link_it_was(
    sandbox: Sandbox, tmp_path: Path, loop: str
) -> None:
    claude_md().parent.mkdir(parents=True)
    second = tmp_path / "second.md"
    claude_md().symlink_to(claude_md() if loop == "to itself" else second)
    second.symlink_to(claude_md())
    links = {p: os.readlink(p) for p in (claude_md(), second)}
    waiting("r1")
    assert pb.act("apply-rule", "r1") == {"ok": False, "error": REFUSED_LOOP}
    assert {p: os.readlink(p) for p in (claude_md(), second) if p.is_symlink()} == links, "each is the link it was"
    assert sorted(p.name for p in claude_md().parent.iterdir()) == ["CLAUDE.md"]
    assert backups(sandbox) == []
    assert rules()[0]["status"] == "proposed"


def test_a_claude_md_that_cannot_be_read_is_refused_in_one_plain_sentence(sandbox: Sandbox) -> None:
    claude_md().mkdir(parents=True)  # a folder where the file should be
    waiting("r1")
    assert pb.act("apply-rule", "r1") == {
        "ok": False,
        "error": "~/.claude/CLAUDE.md could not be read (is a directory), so nothing was changed",
    }
    assert claude_md().is_dir()
    assert backups(sandbox) == []


@pytest.mark.parametrize(
    "seed",
    [
        f"# Notes\nThe app keeps {START} my own words {END} here.\n",
        f"{START} opens the app's block, and {END} closes it.\n",
        f"  {START}\n  {END}\n",
    ],
    ids=["inside a sentence", "starting a line of mine", "indented"],
)
def test_marker_text_that_is_not_a_whole_line_stays_the_persons_own_words(seed: str) -> None:
    mine(seed.encode())
    waiting("r1")
    assert pb.act("apply-rule", "r1") == {"ok": True}
    assert claude_md().read_bytes() == seed.encode() + b"\n" + block(RULE) + b"\n"
    assert pb.act("remove-rule", "r1") == {"ok": True}
    assert claude_md().read_bytes() == seed.encode()


@pytest.mark.parametrize(
    "broken",
    [
        f"{START}\n- half a block\n",
        f"- half a block\n{END}\n",
        f"{END}\n- back to front\n{START}\n",
        f"{START}\n{START}\n- x\n{END}\n",
        f"{START}\n- x\n{END}\n{END}\n",
        f"{START}\n- x\n{END}\n\n{START}\n- y\n{END}\n",
    ],
    ids=["no end", "no start", "end first", "start twice", "end twice", "two blocks"],
)
def test_broken_markers_are_refused_and_the_file_is_left_as_it_was(sandbox: Sandbox, broken: str) -> None:
    text = f"# mine\n\n{broken}".encode()
    mine(text)
    waiting("r1")
    in_use("r2", OTHER)
    assert pb.act("apply-rule", "r1") == {"ok": False, "error": REFUSED_BROKEN}
    assert pb.act("remove-rule", "r2") == {"ok": False, "error": REFUSED_BROKEN}
    assert claude_md().read_bytes() == text
    assert backups(sandbox) == []
    assert [r["status"] for r in rules()] == ["proposed", "applied"]


def test_a_symlinked_claude_md_writes_the_file_it_points_to_and_stays_a_link(sandbox: Sandbox, tmp_path: Path) -> None:
    target = tmp_path / "dotfiles" / "CLAUDE.md"
    target.parent.mkdir()
    target.write_bytes(b"mine\n")
    target.chmod(0o640)
    claude_md().parent.mkdir(parents=True)
    claude_md().symlink_to(target)
    waiting("r1")
    assert pb.act("apply-rule", "r1") == {"ok": True}
    assert claude_md().is_symlink()
    assert os.readlink(claude_md()) == str(target)
    assert target.read_bytes() == b"mine\n\n" + block(RULE) + b"\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
    assert sorted(p.name for p in target.parent.iterdir()) == ["CLAUDE.md"], "no temp file is left"
    assert backups(sandbox) == [b"mine\n"]


def test_each_write_first_copies_the_old_file_into_the_backups_folder(sandbox: Sandbox) -> None:
    mine(b"mine\n")
    waiting("r1")
    waiting("r2", OTHER)
    seen = [b"mine\n"]
    for action, rid in (("apply-rule", "r1"), ("apply-rule", "r2"), ("remove-rule", "r1"), ("remove-rule", "r2")):
        assert pb.act(action, rid) == {"ok": True}
        assert backups(sandbox) == seen, (action, rid)
        seen.append(claude_md().read_bytes())
    names = [p.name for p in sorted((sandbox.data / "backups").iterdir())]
    assert all(re.fullmatch(r"CLAUDE-\d{8}-\d{6}-\d{6}\.md", n) for n in names), names


@pytest.mark.parametrize(
    "original", [b"mine\n", b"mine", b"", None], ids=["ends with a newline", "no newline at its end", "empty", "none"]
)
def test_removing_the_last_rule_gives_back_the_exact_original_file(original: bytes | None) -> None:
    if original is not None:
        mine(original)
    waiting("r1")
    waiting("r2", OTHER)
    assert pb.act("apply-rule", "r1") == {"ok": True}
    assert pb.act("apply-rule", "r2") == {"ok": True}
    assert pb.act("remove-rule", "r1") == {"ok": True}
    assert block(OTHER) in claude_md().read_bytes(), "the block is rebuilt without the removed rule"
    assert pb.act("remove-rule", "r2") == {"ok": True}
    assert (claude_md().read_bytes() if claude_md().exists() else None) == original
    assert [r["status"] for r in rules()] == ["removed", "removed"]
    assert pb.summary()["rules_in_use"] == []


def test_remove_after_the_person_took_the_block_out_by_hand_writes_nothing(sandbox: Sandbox) -> None:
    mine(b"mine\n")
    waiting("r1")
    assert pb.act("apply-rule", "r1") == {"ok": True}
    claude_md().write_bytes(b"mine, edited\n")
    assert pb.act("remove-rule", "r1") == {"ok": True}
    assert claude_md().read_bytes() == b"mine, edited\n"
    assert backups(sandbox) == [b"mine\n"], "the one copy is from Apply: Remove had nothing to write"
    assert rules()[0]["status"] == "removed"


def test_when_the_block_goes_a_line_the_person_added_after_it_stays() -> None:
    mine(b"mine\n")
    waiting("r1")
    assert pb.act("apply-rule", "r1") == {"ok": True}
    claude_md().write_bytes(claude_md().read_bytes() + b"added later\n")
    assert pb.act("remove-rule", "r1") == {"ok": True}
    assert claude_md().read_bytes() == b"mine\nadded later\n"


ROWS = b"# Rules\n- keep replies short\n"


@pytest.mark.parametrize(
    ("original", "edited", "after"),
    [
        (ROWS, b"# Rules\n" + block(RULE) + b"\n- keep replies short\n", ROWS),
        (ROWS, ROWS + block(RULE) + b"\n", ROWS),
        (ROWS, (ROWS + b"\n" + block(RULE) + b"\n").replace(b"\n", b"\r\n"), ROWS.replace(b"\n", b"\r\n") + b"\r\n"),
        (b"intro", b"intro\n\n" + block(RULE) + b"\nmore\n", b"intro\nmore\n"),
        (b"mine\n", b"top\nmine\n\n" + block(RULE) + b"\n", b"top\nmine\n\n"),
    ],
    ids=[
        "moved under the heading",
        "blank line above deleted",
        "turned into CRLF",
        "line added below",
        "line added above",
    ],
)
def test_after_a_hand_edit_the_last_remove_takes_out_the_blocks_lines_and_none_of_the_persons(
    original: bytes, edited: bytes, after: bytes
) -> None:
    """The blank line this app added goes only while every byte above the block is as this app left it: else it can't
    be told from one of the person's, so it stays. A line below the block keeps the newline it needs."""
    mine(original)
    waiting("r1")
    assert pb.act("apply-rule", "r1") == {"ok": True}
    claude_md().write_bytes(edited)
    assert pb.act("remove-rule", "r1") == {"ok": True}
    assert claude_md().read_bytes() == after


# ---------- counting after the fix ----------


def test_a_repeat_of_an_applied_rule_counts_only_the_moments_after_it_was_applied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    in_use("r1")  # applied at 12:00 on Jan 3 in Tokyo
    # 10:00 on Jan 2 (before it was applied), 10:00 on Jan 4 and 01:00 on Jan 5, in Tokyo
    pb.dump(
        "moments.json",
        [stuck("m1", "2099-01-02T01:00:00Z"), stuck("m2", "2099-01-04T01:00:00Z"), stuck("m3", "2099-01-04T16:00:00Z")],
    )
    answers(monkeypatch, rule_group(ids=["m1", "m2", "m3"], repeat_of="r1"))
    pb.discover()
    [r] = rules()
    assert r["again"] == ["2099-01-04", "2099-01-05"]
    assert statuses() == ["again:r1"] * 3, "none forms a group"
    assert pb.summary()["rules_in_use"][0]["again"] == ["2099-01-04", "2099-01-05"]
    assert pb.summary()["drafts"] == []


def test_a_group_covered_by_a_playbook_installed_from_discovery_counts_only_after_it_was_installed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    draft = {"name": "use-the-dag", "stuck": "runs cron", "ids": [], "sessions": 1, "days": 2, "tests": []}
    pb.dump("drafts.json", {"use-the-dag": draft | {"patched": False, "created": "2099-01-01", "status": "ready"}})
    text = paths.playbooks_dir() / "drafts" / "use-the-dag" / "SKILL.md"
    text.parent.mkdir(parents=True)
    text.write_text(f"---\nname: use-the-dag\n---\nUse the DAG.\n\n{pb.MARK}\n")
    assert pb.act("install", "use-the-dag") == {"ok": True}
    installed = datetime.datetime.fromisoformat(pb.load("drafts.json", {})["use-the-dag"]["installed_at"])
    before, after = installed - datetime.timedelta(hours=25), installed + datetime.timedelta(hours=1)
    pb.dump(
        "moments.json", [stuck(f"m{i}", t.astimezone(datetime.UTC).isoformat()) for i, t in enumerate([before, after])]
    )
    answers(
        monkeypatch,
        {"name": "cron", "kind": "playbook", "stuck": "runs cron", "ids": ["m0", "m1"]} | {"covered_by": "use-the-dag"},
    )
    pb.discover()
    assert pb.load("drafts.json", {})["use-the-dag"]["again"] == [after.astimezone().date().isoformat()]
    assert statuses() == ["covered:use-the-dag"] * 2
    assert [(d["slug"], d["again"]) for d in pb.summary()["installed"]] == [("use-the-dag", 1)]


def test_a_playbook_installed_before_counting_began_gets_no_count(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its moments from before were never counted, so a number would claim more than was measured."""
    old = {"name": "use-the-dag", "stuck": "runs cron", "ids": [], "sessions": 2, "tests": [], "patched": False}
    pb.dump("drafts.json", {"use-the-dag": old | {"created": "2098", "status": "installed", "installed_at": "2098"}})
    two_days()
    answers(
        monkeypatch,
        {"name": "cron", "kind": "playbook", "stuck": "runs cron", "ids": ["m1", "m2"]} | {"covered_by": "use-the-dag"},
    )
    pb.discover()
    assert "again" not in pb.load("drafts.json", {})["use-the-dag"]
    assert statuses() == ["covered:use-the-dag"] * 2
    assert "again" not in pb.summary()["installed"][0]


def stopped_mid_draft(fake: JobClaude) -> Callable[..., Any]:
    """Ctrl-C on serve while a run writes a draft: a KeyboardInterrupt, which `except Exception` lets through."""

    def call(prompt: str, *args: Any, **kw: Any) -> Any:
        if prompt.startswith("An AI agent kept getting stuck on this:"):
            raise KeyboardInterrupt
        return fake(prompt, *args, **kw)

    return call


@pytest.mark.parametrize("fix", ["a rule in use, by its id", "a rule in use, by its line", "a playbook from discovery"])
def test_a_run_stopped_mid_draft_and_run_again_counts_each_repeat_once(
    monkeypatch: pytest.MonkeyPatch, fix: str
) -> None:
    """The stopped run saved its count but not its moments' statuses, so the next run counts the same moments again."""
    in_use("r1")  # applied at 12:00 on Jan 3 in Tokyo
    d = {"name": "use-the-dag", "stuck": "runs cron", "ids": [], "sessions": 2, "days": 2, "tests": [], "again": []}
    d |= {"patched": False, "created": "2099-01-01", "status": "installed", "installed_at": "2099-01-03T03:00:00Z"}
    pb.dump("drafts.json", {"use-the-dag": d})
    pb.dump("moments.json", [stuck("m1", DAY4), stuck("m2", DAY5), stuck("m3", DAY1), stuck("m4", DAY2)])
    again = {
        "a rule in use, by its id": rule_group(ids=["m1", "m2"], repeat_of="r1"),
        "a rule in use, by its line": rule_group(ids=["m1", "m2"]),
        "a playbook from discovery": {"name": "cron", "kind": "playbook", "stuck": "runs cron", "ids": ["m1", "m2"]}
        | {"covered_by": "use-the-dag"},
    }[fix]
    new = {"name": "tag first", "kind": "playbook", "stuck": "ships untagged", "ids": ["m3", "m4"]}

    def counted() -> list[str]:
        days: list[str] = (pb.load("drafts.json", {})["use-the-dag"] if "playbook" in fix else rules()[0])["again"]
        return days

    monkeypatch.setattr(pb, "claude", stopped_mid_draft(JobClaude(lambda ms: [dict(again), dict(new)])))
    with pytest.raises(KeyboardInterrupt):
        pb.discover()
    assert counted() == ["2099-01-04", "2099-01-05"]
    assert statuses() == ["open"] * 4, "as the stopped run left them"
    answers(monkeypatch, again)
    pb.discover()
    assert counted() == ["2099-01-04", "2099-01-05"], "the same two moments, counted once"
    done = "covered:use-the-dag" if "playbook" in fix else "again:r1"
    assert statuses() == ["open", "open", done, done], "m3 and m4 (Jan 1 and 2) wait for their draft"


@pytest.mark.parametrize("repeat_of", ["nope", "r-waiting", "r-removed"])
def test_a_repeat_of_a_rule_that_is_not_in_use_is_grouped_as_usual(
    monkeypatch: pytest.MonkeyPatch, repeat_of: str
) -> None:
    waiting("r-waiting", OTHER)
    waiting("r-removed", "Name the failing step.", status="removed", applied_at="2099-01-01T00:00:00Z")
    two_days()
    answers(
        monkeypatch,
        {"name": "use the dag", "kind": "playbook", "stuck": "runs cron", "ids": ["m1", "m2"]}
        | {"repeat_of": repeat_of},
    )
    pb.discover()
    assert [d["slug"] for d in pb.summary()["drafts"]] == ["use-the-dag"]
    assert statuses() == ["draft:use-the-dag"] * 2
    assert all(r["again"] == [] for r in rules())
