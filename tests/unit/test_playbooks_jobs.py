"""The playbook jobs in one process: scan, discover, install / discard, prune, and the terms they find.

Claude answers in-process (tests/fakes/jobs.py), so each test controls exactly what a job is told;
tests/integration/test_playbook_jobs.py runs the same jobs as launchd does, against the fake claude.
"""

import datetime
import json
import os
from pathlib import Path
from typing import Any

import pytest

from ai_fact import paths
from ai_fact import playbooks as pb
from tests.fakes.jobs import JobClaude, Moment, ids, moments, stuck
from tests.fakes.sessions import bystanders, session


@pytest.fixture
def logs(hand_made: Path) -> Path:
    """Two people correct the same cron mistake, a day apart; a headless run and turns nobody typed must not count."""
    p = paths.projects_dir() / "p"
    p.mkdir(parents=True)
    (p / "a.jsonl").write_text(session("sessa", "ran the cron"))
    (p / "b.jsonl").write_text(session("sessb", "kicked off the cron job", day="2099-01-02"))
    (p / "c.jsonl").write_text(session("headless", "ran the cron", entrypoint="sdk-cli"))  # a claude -p run
    (p / "d.jsonl").write_text(bystanders())
    return p


@pytest.fixture
def job_claude(monkeypatch: pytest.MonkeyPatch) -> JobClaude:
    fake = JobClaude()
    monkeypatch.setattr(pb, "claude", fake)
    return fake


@pytest.fixture
def discovered(logs: Path, job_claude: JobClaude) -> None:
    pb.discover()


@pytest.fixture
def installed(discovered: None) -> None:
    pb.act("install", "use-airflow-not-cron")


def data() -> Path:
    return paths.playbooks_dir()


def skills() -> Path:
    return paths.skills_dir()


# ---------- scan ----------


def test_scan_finds_each_pushback_and_question_a_person_typed(logs: Path) -> None:
    state: dict[str, Any] = {}
    found = pb.scan(state)
    assert sorted(m["kind"] for m in found) == ["asked"] * 2 + ["corrected"] * 4, found
    c = next(m for m in found if m["kind"] == "corrected")
    assert c["task"] == "deploy the fix", c
    assert "cron" in c["agent"], c
    assert "Airflow" in c["person"], c


def test_scan_counts_each_skill_use(logs: Path) -> None:
    state: dict[str, Any] = {}
    pb.scan(state)
    assert sorted(state["usage"]["airflow-trigger"]) == ["2099-01-01", "2099-01-02"], state["usage"]


def test_a_second_scan_reads_only_whats_new(logs: Path) -> None:
    state: dict[str, Any] = {}
    pb.scan(state)
    assert pb.scan(state) == [], "a second scan reads only what's new"


def test_a_half_written_line_is_read_next_time(logs: Path) -> None:
    f = logs / "a.jsonl"
    whole = f.read_text()
    f.write_text(whole[: whole.index("\n", whole.index('"no, you used')) - 5])  # Claude Code mid-write
    state: dict[str, Any] = {}
    assert [m["kind"] for m in pb.scan(state) if m["session"] == "sessa"] == []
    f.write_text(whole)
    assert sorted(m["kind"] for m in pb.scan(state) if m["session"] == "sessa") == ["asked", "corrected", "corrected"]


def test_a_replaced_log_is_read_again_from_the_start(logs: Path) -> None:
    state: dict[str, Any] = {}
    pb.scan(state)
    (logs / "a.jsonl").write_text(session("sesse", "ran it"))  # smaller than what was read: a new file
    assert {m["session"] for m in pb.scan(state)} == {"sesse"}


def test_a_log_older_than_30_days_is_skipped_on_the_first_scan(logs: Path) -> None:
    old = (datetime.datetime.now() - datetime.timedelta(days=31)).timestamp()
    os.utime(logs / "a.jsonl", (old, old))
    assert {m["session"] for m in pb.scan({})} == {"sessb"}


def test_side_chains_broken_lines_and_system_reminders_are_not_pushback() -> None:
    p = paths.projects_dir() / "p"
    p.mkdir(parents=True)
    first, reply, pushback = session("sessf", "ran the cron").splitlines(keepends=True)[:3]

    def variant(**kw: Any) -> str:  # compact like Claude Code, or the scanner's byte filter skips it
        return json.dumps(json.loads(pushback) | kw, separators=(",", ":")) + "\n"

    reminder = {"role": "user", "content": "<system-reminder>?? wrong</system-reminder>"}
    (p / "f.jsonl").write_text(
        first
        + reply
        + '{"type":"user", not json\n'
        + variant(uuid="side", isSidechain=True)
        + variant(uuid="reminder", message=reminder)
        + variant(uuid="real")
    )
    assert [m["id"] for m in pb.scan({})] == ["real"], "only the person's own pushback is a moment"


# ---------- discover ----------


@pytest.mark.usefixtures("discovered")
def test_messages_in_a_row_are_one_moment_that_keeps_every_word() -> None:
    fixes = [m for m in moments() if m["kind"] == "corrected"]
    assert len(fixes) == 2, "two messages in a row are one moment per session"
    assert all(m["person"] == "no, you used the cron again, it's Airflow / ??" for m in fixes), fixes
    assert all(m["after"].startswith("Right, triggering") for m in fixes), fixes


@pytest.mark.usefixtures("discovered")
def test_only_the_recurring_group_is_drafted_tested_and_patched_once() -> None:
    s = pb.summary()
    assert [d["slug"] for d in s["drafts"]] == ["use-airflow-not-cron"], s
    d = s["drafts"][0]
    assert (d["pass"], d["total"], d["patched"], d["seen"], d["sessions"]) == (4, 4, True, 2, 2), d


@pytest.mark.usefixtures("discovered")
def test_a_draft_carries_its_name_and_our_marker_without_fences() -> None:
    text = (data() / "drafts" / "use-airflow-not-cron" / "SKILL.md").read_text()
    assert "name: use-airflow-not-cron" in text, text
    assert pb.MARK in text, text
    assert "```" not in text, text


@pytest.mark.usefixtures("discovered")
def test_discovery_records_what_it_did(job_claude: JobClaude) -> None:
    last = json.loads((data() / "state.json").read_text())["last_discover"]
    assert (last["moments"], last["open"], last["drafts"]) == (4, 2, 1)
    assert job_claude.calls.count(pb.VERDICTS) == 2, "judged, patched, judged again"
    assert sorted(m["status"] for m in moments()) == ["draft:use-airflow-not-cron"] * 2 + ["open"] * 2


def test_a_group_an_installed_skill_covers_is_not_drafted(logs: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def covered(ms: list[Moment]) -> list[dict[str, Any]]:
        return [
            {"name": "cron", "kind": "playbook", "stuck": "s", "ids": ids(ms, "corrected"), "covered_by": "hand-made"}
        ]

    fake = JobClaude(covered)
    monkeypatch.setattr(pb, "claude", fake)
    pb.discover()
    assert fake.calls == [pb.GROUPS]
    assert sorted(m["status"] for m in moments()) == ["covered:hand-made"] * 2 + ["open"] * 2


def test_a_word_mix_up_becomes_a_term_a_person_adds_to_the_glossary(
    logs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def terms(ms: list[Moment]) -> list[dict[str, Any]]:
        return [
            {"name": "cron", "kind": "term", "term": "the cron", "means": "the Airflow DAG", "stuck": "s"}
            | {"ids": ids(ms, "corrected")},
            {"name": "repo", "kind": "term", "term": "the repo", "means": "data-pipelines", "stuck": "s"}
            | {"ids": ids(ms, "asked")},
        ]

    monkeypatch.setattr(pb, "claude", JobClaude(terms))
    pb.discover()
    cron, repo = pb.summary()["terms"]
    assert (cron["term"], cron["means"], cron["status"], repo["term"]) == (
        "the cron",
        "the Airflow DAG",
        "proposed",
        "the repo",
    )
    assert all(m["status"] == "term" for m in moments())
    assert pb.act("add-term", cron["id"])["ok"]
    assert pb.act("drop-term", repo["id"])["ok"]
    glossary = (skills() / "team-terms" / "SKILL.md").read_text()
    assert "- **the cron** means the Airflow DAG" in glossary
    assert "the repo" not in glossary
    assert pb.MARK in glossary
    assert [t["term"] for t in pb.summary()["glossary"]] == ["the cron"]
    assert pb.summary()["terms"] == []
    assert pb.act("add-term", cron["id"]) == {"ok": False, "error": "no such term"}, "a term is added once"


def test_the_glossary_never_overwrites_a_hand_made_team_terms_skill() -> None:
    mine = skills() / "team-terms" / "SKILL.md"
    mine.parent.mkdir(parents=True)
    mine.write_text("---\nname: team-terms\n---\nmy words\n")
    pb.dump("terms.json", [{"id": "t1", "term": "x", "means": "y", "status": "proposed"}])
    r = pb.act("add-term", "t1")
    assert r == {"ok": False, "error": "~/.claude/skills/team-terms/ is a skill made outside this app"}
    assert mine.read_text() == "---\nname: team-terms\n---\nmy words\n"
    assert pb.load("terms.json", [])[0]["status"] == "proposed"


def test_a_draft_never_takes_the_name_of_an_installed_skill(logs: Path, job_claude: JobClaude) -> None:
    (skills() / "use-airflow-not-cron").mkdir(parents=True)
    pb.discover()
    assert [d["slug"] for d in pb.summary()["drafts"]] == ["use-airflow-not-cron-2"]
    assert "name: use-airflow-not-cron-2" in (data() / "drafts" / "use-airflow-not-cron-2" / "SKILL.md").read_text()


def test_one_draft_that_fails_does_not_stop_the_next(
    logs: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def two(ms: list[Moment]) -> list[dict[str, Any]]:
        return [
            {"name": "breaks", "kind": "playbook", "stuck": "it breaks", "ids": ids(ms, "corrected")},
            {"name": "asks the repo", "kind": "playbook", "stuck": "asks which repo", "ids": ids(ms, "asked")},
        ]

    fake = JobClaude(two)
    fake.fail_on = "stuck on this: it breaks"
    monkeypatch.setattr(pb, "claude", fake)
    pb.discover()
    assert [d["slug"] for d in pb.summary()["drafts"]] == ["asks-the-repo"]
    assert "  failed: claude stopped" in capsys.readouterr().out
    assert sorted(m["status"] for m in moments()) == ["draft:asks-the-repo"] * 2 + ["open"] * 2


def test_a_run_drafts_at_most_max_drafts(
    logs: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def two(ms: list[Moment]) -> list[dict[str, Any]]:
        return [
            {"name": "first", "kind": "playbook", "stuck": "a", "ids": ids(ms, "corrected")},
            {"name": "second", "kind": "playbook", "stuck": "b", "ids": ids(ms, "asked")},
        ]

    monkeypatch.setattr(pb, "MAX_DRAFTS", 1)
    monkeypatch.setattr(pb, "claude", JobClaude(two))
    pb.discover()
    assert [d["slug"] for d in pb.summary()["drafts"]] == ["first"]
    assert "later: second (2x) waits for the next run (cap 1 drafts a run)" in capsys.readouterr().out


def test_a_moment_that_never_recurs_expires_after_30_days() -> None:
    old = {"id": "old", "at": "2020-01-01T00:00:00Z", "session": "s", "kind": "asked", "status": "open"}
    pb.dump("moments.json", [old | {"task": "t", "agent": "a", "person": "p", "after": ""}])
    pb.discover()
    assert [m["status"] for m in moments()] == ["expired"]


# ---------- a cause recurs once it is seen on 2 days, in this machine's time zone ----------


def one_cause(ms: list[Moment]) -> list[dict[str, Any]]:
    return [{"name": "use the dag", "kind": "playbook", "stuck": "runs cron", "ids": [m["id"] for m in ms]}]


@pytest.mark.usefixtures("tokyo")
def test_moments_on_one_local_day_are_not_drafted_however_many_sessions_and_stay_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 01:00, 12:00 and 23:00 on Jan 1 in Tokyo, in 3 sessions; the first is still Dec 31 in UTC
    pb.dump(
        "moments.json",
        [stuck("m1", "2098-12-31T16:00:00Z"), stuck("m2", "2099-01-01T03:00:00Z"), stuck("m3", "2099-01-01T14:00:00Z")],
    )
    fake = JobClaude(one_cause)
    monkeypatch.setattr(pb, "claude", fake)
    pb.discover()
    assert fake.calls == [pb.GROUPS], "grouped, and nothing drafted"
    assert pb.summary()["drafts"] == []
    assert [m["status"] for m in moments()] == ["open"] * 3, "it waits for a second day"


@pytest.mark.usefixtures("tokyo")
def test_a_cause_seen_on_two_local_days_is_drafted_even_in_one_session_and_records_its_days(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pb.dump("moments.json", [stuck("m1", "2099-01-01T01:00:00Z", "s1"), stuck("m2", "2099-01-02T01:00:00Z", "s1")])
    monkeypatch.setattr(pb, "claude", JobClaude(one_cause))
    pb.discover()
    [d] = pb.summary()["drafts"]
    assert (d["slug"], d["seen"], d["days"], d["sessions"]) == ("use-the-dag", 2, 2, 1), d
    assert pb.load("drafts.json", {})["use-the-dag"]["days"] == 2
    assert "draft: use-the-dag (2x on 2 days): runs cron" in capsys.readouterr().out
    assert [m["status"] for m in moments()] == ["draft:use-the-dag"] * 2


@pytest.mark.usefixtures("tokyo")
def test_two_moments_an_hour_apart_across_local_midnight_are_two_days(monkeypatch: pytest.MonkeyPatch) -> None:
    # 23:30 on Jan 1 and 00:30 on Jan 2 in Tokyo, both on Jan 1 in UTC
    pb.dump("moments.json", [stuck("m1", "2099-01-01T14:30:00Z", "s1"), stuck("m2", "2099-01-01T15:30:00Z", "s1")])
    monkeypatch.setattr(pb, "claude", JobClaude(one_cause))
    pb.discover()
    assert [(d["slug"], d["days"]) for d in pb.summary()["drafts"]] == [("use-the-dag", 2)]


# ---------- install / discard ----------


@pytest.mark.usefixtures("discovered")
def test_install_writes_the_skill_with_our_marker() -> None:
    assert pb.act("install", "use-airflow-not-cron")["ok"]
    assert pb.MARK in (skills() / "use-airflow-not-cron" / "SKILL.md").read_text()
    assert pb.summary()["installed"][0]["slug"] == "use-airflow-not-cron"


@pytest.mark.usefixtures("installed")
def test_a_hand_made_skill_is_never_overwritten_and_discard_hides_a_draft(hand_made: Path) -> None:
    drafts = json.loads((data() / "drafts.json").read_text())
    drafts["hand-made"] = dict(drafts["use-airflow-not-cron"], status="ready")
    pb.dump("drafts.json", drafts)
    (data() / "drafts" / "hand-made").mkdir()
    (data() / "drafts" / "hand-made" / "SKILL.md").write_text("x")
    assert not pb.act("install", "hand-made")["ok"]
    assert hand_made.read_text().endswith("by hand\n")
    assert pb.act("discard", "hand-made")["ok"]
    assert not pb.summary()["drafts"]


@pytest.mark.usefixtures("installed")
def test_a_draft_that_is_gone_or_done_cannot_be_installed_or_discarded() -> None:
    for action in ("install", "discard"):
        assert pb.act(action, "use-airflow-not-cron") == {"ok": False, "error": "no such draft"}
        assert pb.act(action, "nope") == {"ok": False, "error": "no such draft"}


@pytest.mark.usefixtures("discovered")
def test_view_shows_the_draft_then_the_installed_skill_and_its_moments() -> None:
    v = pb.view("use-airflow-not-cron")
    assert v["skill"] == (data() / "drafts" / "use-airflow-not-cron" / "SKILL.md").read_text()
    assert sorted(m["session"] for m in v["moments"]) == ["sessa", "sessb"]
    assert v["meta"]["status"] == "ready"
    pb.act("install", "use-airflow-not-cron")
    (skills() / "use-airflow-not-cron" / "SKILL.md").write_text("edited by hand")
    assert pb.view("use-airflow-not-cron")["skill"] == "edited by hand"
    assert pb.view("nope") == {"error": "no such playbook"}


# ---------- prune ----------


@pytest.mark.usefixtures("installed")
def test_prune_proposes_only_our_playbooks_and_applying_a_delete_archives_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pb,
        "claude",
        lambda *a, **k: {
            "proposals": [
                {"action": "delete", "targets": ["use-airflow-not-cron"], "reason": "unused"},
                {"action": "delete", "targets": ["hand-made"], "reason": "not ours"},
            ]
        },
    )
    pb.prune()
    props = pb.summary()["proposals"]
    assert [p["targets"] for p in props] == [["use-airflow-not-cron"]], props
    assert pb.act("apply", props[0]["id"])["ok"]
    assert not (skills() / "use-airflow-not-cron").exists()
    assert list((data() / "archive").iterdir())
    assert (skills() / "hand-made").exists()


@pytest.mark.usefixtures("installed")
def test_a_merge_or_trim_needs_its_new_text(monkeypatch: pytest.MonkeyPatch) -> None:
    ours = "use-airflow-not-cron"
    monkeypatch.setattr(
        pb,
        "claude",
        lambda *a, **k: {
            "proposals": [
                {"action": "merge", "targets": [ours, ours], "reason": "no text"},
                {"action": "trim", "targets": [ours], "reason": "stale", "text": "---\nname: x\n---\nshorter\n"},
                {"action": "delete", "targets": [], "reason": "no target"},
            ]
        },
    )
    pb.prune()
    assert [p["action"] for p in pb.summary()["proposals"]] == ["trim"]
    assert json.loads((data() / "state.json").read_text())["last_prune"]["proposals"] == 1


@pytest.mark.usefixtures("installed")
def test_applying_a_merge_keeps_one_archives_the_other_and_both_sets_of_rules() -> None:
    keep, drop = skills() / "use-airflow-not-cron" / "SKILL.md", skills() / "airflow-two" / "SKILL.md"
    drop.parent.mkdir(parents=True)
    drop.write_text(f"---\nname: airflow-two\n---\nold\n\n{pb.LEARNED}\n- rule from two\n\n{pb.MARK}\n")
    keep.write_text(pb.with_rules(keep.read_text(), "- rule from one"))
    pb.change("drafts.json", {}, lambda d: d.update({"airflow-two": {"status": "installed"}}))
    merge = {"id": "m1", "action": "merge", "targets": ["use-airflow-not-cron", "airflow-two"], "status": "open"}
    pb.dump("proposals.json", [merge | {"reason": "same job", "text": "---\nname: whatever\n---\nmerged body\n"}])
    assert pb.act("apply", "m1") == {"ok": True}
    text = keep.read_text()
    assert text.startswith("---\nname: use-airflow-not-cron\n---\nmerged body\n")
    assert pb.MARK in text
    assert pb.learned_rules(text) == ["- rule from one", "- rule from two"]
    assert not drop.parent.exists()
    assert len(list((data() / "archive").iterdir())) == 1
    assert pb.load("drafts.json", {})["airflow-two"]["status"] == "merged into use-airflow-not-cron"


def test_a_proposal_cannot_touch_a_skill_this_app_did_not_make(hand_made: Path) -> None:
    pb.dump("proposals.json", [{"id": "d1", "action": "delete", "targets": ["hand-made"], "status": "open"}])
    assert pb.act("apply", "d1") == {"ok": False, "error": "a target isn't a playbook this app made"}
    assert hand_made.exists()
    assert pb.act("dismiss", "d1") == {"ok": True}
    assert pb.act("dismiss", "d1") == {
        "ok": False,
        "error": "no such proposal",
    }


def test_prune_keeps_90_days_of_skill_use_and_needs_something_installed(capsys: pytest.CaptureFixture[str]) -> None:
    today = datetime.date.today().isoformat()
    pb.dump("state.json", {"usage": {"old-skill": ["2000-01-01", today]}})
    pb.prune()
    assert pb.load("state.json", {})["usage"] == {"old-skill": [today]}
    assert "nothing installed by discovery yet: nothing to prune" in capsys.readouterr().out


def test_an_unknown_action_is_refused() -> None:
    assert pb.act("bogus", "x") == {"ok": False, "error": "unknown action bogus"}
    assert pb.act("drop-term", "x") == {"ok": False, "error": "no such term"}
    assert pb.act("apply", "x") == {"ok": False, "error": "no such proposal"}
