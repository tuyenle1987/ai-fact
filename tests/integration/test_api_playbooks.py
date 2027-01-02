"""Main Hall -> Playbooks: GET /api/playbooks and /api/playbooks/view, the clicks on POST /api/playbooks/act, and
the library: GET /api/playbooks/library and /api/playbooks/library/read."""

import datetime
import errno
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ai_fact import paths
from ai_fact import playbooks as pb
from tests.conftest import HAND_MADE, Sandbox, script
from tests.integration.api_client import page_client

DRAFT = {
    "name": "use-airflow",
    "stuck": "uses cron instead of Airflow",
    "ids": ["m1", "m2", "m9"],
    "sessions": 2,
    "tests": [{"pass": True}, {"pass": False}],
    "patched": True,
    "created": "2099-01-01T09:00:00",
    "status": "ready",
}
ROW = {  # DRAFT as a row of the screen
    "slug": "use-airflow",
    "stuck": "uses cron instead of Airflow",
    "seen": 3,
    "sessions": 2,
    "status": "ready",
    "pass": 1,
    "total": 2,
    "patched": True,
    "created": "2099-01-01T09:00:00",
    "uses": 0,
}
NOT_SCHEDULED = {"playbook-miner": "off", "playbook-pruner": "off"}


@pytest.fixture
def api() -> Iterator[TestClient]:
    with page_client() as client:
        yield client


def write(name: str, obj: Any) -> None:
    paths.playbooks_dir().mkdir(parents=True, exist_ok=True)
    (paths.playbooks_dir() / name).write_text(json.dumps(obj))


def read(name: str) -> Any:
    return json.loads((paths.playbooks_dir() / name).read_text())


def draft_skill(slug: str, text: str) -> None:
    f = paths.playbooks_dir() / "drafts" / slug / "SKILL.md"
    f.parent.mkdir(parents=True)
    f.write_text(text)


# ---------- GET /api/playbooks ----------


def test_before_discovery_has_run_the_screen_is_empty(api: TestClient) -> None:
    assert api.get("/api/playbooks").json() == {
        "drafts": [],
        "installed": [],
        "terms": [],
        "glossary": [],
        "rules": [],
        "rules_in_use": [],
        "proposals": [],
        "last": {"discover": None, "prune": None},
        "schedule": NOT_SCHEDULED,
        "skills": [],
        "running": False,
    }


def test_the_screen_shows_what_discovery_and_pruning_made(api: TestClient, hand_made: Path) -> None:
    today = datetime.date.today().isoformat()
    write(
        "drafts.json",
        {"use-airflow": DRAFT, "old-one": {**DRAFT, "status": "installed"}, "gone": {**DRAFT, "status": "discarded"}},
    )
    write("state.json", {"usage": {"old-one": [today, "2000-01-01"]}, "last_discover": {"at": "2099", "drafts": 1}})
    terms = [
        {"id": "t1", "term": "DAG", "means": "an Airflow job", "stuck": "asked", "ids": ["m3"], "status": "proposed"},
        {"id": "t2", "term": "the board", "means": "the team's Jira board", "status": "added", "at": "2"},
        {"id": "t3", "term": "zap", "status": "dropped"},
    ]
    write("terms.json", terms)
    proposals = [
        {"id": "1-0", "action": "delete", "targets": ["old-one"], "reason": "unused", "status": "open", "at": "1"},
        {"id": "1-1", "action": "merge", "targets": ["a", "b"], "reason": "same", "status": "dismissed", "at": "1"},
        {"id": "2-w", "action": "learn", "targets": ["fix"], "new": True, "talk": [["dev", "hi"]], "status": "open"},
    ]
    write("proposals.json", proposals)
    assert api.get("/api/playbooks").json() == {
        "drafts": [ROW],
        "installed": [{**ROW, "slug": "old-one", "status": "installed", "uses": 1}],  # used once in 30 days
        "terms": [terms[0]],
        "glossary": [terms[1]],
        "rules": [],
        "rules_in_use": [],
        "proposals": [proposals[0], proposals[2]],  # every field a proposal carries
        "last": {"discover": {"at": "2099", "drafts": 1}, "prune": None},
        "schedule": NOT_SCHEDULED,
        "skills": [{"slug": "hand-made", "name": "hand-made", "description": "mine"}],
        "running": False,
    }


def test_the_screen_shows_the_days_a_draft_was_seen_on_the_rules_and_what_was_seen_again(api: TestClient) -> None:
    again = ["2099-01-04", "2099-01-05"]
    write(
        "drafts.json",
        {"use-airflow": {**DRAFT, "days": 2}, "old-one": {**DRAFT, "status": "installed", "again": again}},
    )
    rules = [
        {
            "id": "r1",
            "rule": "Read the log first.",
            "where": "every task",
            "ids": ["m1", "m2"],
            "days": 2,
            "status": "proposed",
        },
        {
            "id": "r2",
            "rule": "Tag it.",
            "where": "deploy-steps",
            "status": "applied",
            "applied_at": "2099-01-03",
            "again": again,
        },
        {"id": "r3", "rule": "Dismissed.", "where": "every task", "status": "dismissed"},
        {"id": "r4", "rule": "Removed.", "where": "every task", "status": "removed"},
    ]
    write("rules.json", rules)
    r = api.get("/api/playbooks").json()
    assert r["drafts"] == [{**ROW, "days": 2}], "a draft from before the 2-day rule has no days (above)"
    assert r["installed"] == [{**ROW, "slug": "old-one", "status": "installed", "again": 2}]
    assert (r["rules"], r["rules_in_use"]) == ([rules[0]], [rules[1]])


def test_a_rule_for_every_task_is_applied_then_removed_through_the_act_route(api: TestClient, sandbox: Sandbox) -> None:
    rule = {"id": "r1", "rule": "Read the log first.", "example": "e", "where": "every task", "ids": [], "days": 2}
    write("rules.json", [rule | {"status": "proposed", "at": "2099-01-02", "applied_at": None, "again": []}])
    md = sandbox.home / ".claude" / "CLAUDE.md"
    assert api.post("/api/playbooks/act", json={"action": "apply-rule", "id": "r1"}).json() == {"ok": True}
    assert "\n- Read the log first.\n" in md.read_text()
    assert api.get("/api/playbooks").json()["rules_in_use"][0]["status"] == "applied"
    assert api.post("/api/playbooks/act", json={"action": "remove-rule", "id": "r1"}).json() == {"ok": True}
    assert not md.exists(), "this app made the file, and nothing else was in it"
    assert read("rules.json")[0]["status"] == "removed"


def test_a_schedule_is_on_only_when_launchd_has_it_loaded(api: TestClient, sandbox: Sandbox) -> None:
    agents = sandbox.home / "Library" / "LaunchAgents"
    agents.mkdir(parents=True)
    for job in NOT_SCHEDULED:
        (agents / f"com.local.{job}.plist").write_text("<plist/>")
    assert api.get("/api/playbooks").json()["schedule"] == {"playbook-miner": "written", "playbook-pruner": "written"}
    script(sandbox.bin / "launchctl", f'echo "$@" >> "{sandbox.launchctl_log}"\n[ "$2" = com.local.playbook-miner ]')
    assert api.get("/api/playbooks").json()["schedule"] == {"playbook-miner": "on", "playbook-pruner": "written"}
    asked = sandbox.launchctl_log.read_text().splitlines()[-2:]
    assert asked == ["list com.local.playbook-miner", "list com.local.playbook-pruner"]  # it only asks


def test_the_screen_knows_when_discovery_or_pruning_is_running(api: TestClient, sandbox: Sandbox) -> None:
    (sandbox.data / "logs").mkdir(parents=True)
    (sandbox.data / "logs" / "playbook-pruner.log").write_text(
        f"=== run playbook-pruner - 2099 pid={os.getpid()} ===\n"
    )
    assert api.get("/api/playbooks").json()["running"] is True


# ---------- GET /api/playbooks/view ----------


def test_a_draft_shows_its_skill_and_the_moments_it_came_from(api: TestClient) -> None:
    write("drafts.json", {"use-airflow": DRAFT})
    moments = [{"id": "m1", "text": "use airflow"}, {"id": "m2", "text": "not cron", "who": "a1"}, {"id": "m5"}]
    write("moments.json", moments)
    draft_skill("use-airflow", "---\nname: use-airflow\n---\nTrigger the DAG.\n")
    assert api.get("/api/playbooks/view?slug=use-airflow").json() == {
        "slug": "use-airflow",
        "skill": "---\nname: use-airflow\n---\nTrigger the DAG.\n",
        "meta": DRAFT,
        "moments": moments[:2],  # m9 is no longer kept: left out
    }


def test_an_installed_playbook_shows_the_skill_claude_code_loads(api: TestClient, sandbox: Sandbox) -> None:
    write("drafts.json", {"use-airflow": {**DRAFT, "status": "installed"}})
    draft_skill("use-airflow", "the draft")
    skill = sandbox.home / ".claude" / "skills" / "use-airflow" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("installed, with learned rules")
    assert api.get("/api/playbooks/view?slug=use-airflow").json()["skill"] == "installed, with learned rules"


def test_an_unknown_playbook_and_a_slug_that_tries_to_leave_the_folder(api: TestClient) -> None:
    write("drafts.json", {"use-airflow": DRAFT})
    assert api.get("/api/playbooks/view?slug=nope").json() == {"error": "no such playbook"}
    assert api.get("/api/playbooks/view").json() == {"error": "no such playbook"}
    assert api.get("/api/playbooks/view?slug=../Use-Airflow").json()["slug"] == "use-airflow"  # cut to its name
    assert api.get("/api/playbooks/viewer?slug=use-airflow").json()["slug"] == "use-airflow"  # startswith, as before


# ---------- POST /api/playbooks/act ----------


def test_installing_a_draft_puts_it_where_claude_code_loads_skills(api: TestClient, sandbox: Sandbox) -> None:
    write("drafts.json", {"use-airflow": DRAFT})
    draft_skill("use-airflow", "the draft")
    assert api.post("/api/playbooks/act", json={"action": "install", "id": "use-airflow"}).json() == {"ok": True}
    assert (sandbox.home / ".claude" / "skills" / "use-airflow" / "SKILL.md").read_text() == "the draft"
    assert read("drafts.json")["use-airflow"]["status"] == "installed"
    again = api.post("/api/playbooks/act", json={"action": "install", "id": "use-airflow"}).json()
    assert again == {"ok": False, "error": "no such draft"}


def test_a_draft_never_lands_on_a_skill_made_by_hand(api: TestClient, hand_made: Path) -> None:
    write("drafts.json", {"hand-made": DRAFT})
    draft_skill("hand-made", "the draft")
    r = api.post("/api/playbooks/act", json={"action": "install", "id": "hand-made"}).json()
    assert r == {"ok": False, "error": "~/.claude/skills/hand-made/ already holds a skill made outside this app"}
    assert hand_made.read_text() == HAND_MADE


@pytest.mark.parametrize(
    ("body", "answer"),
    [
        ({"action": "discard", "id": "use-airflow"}, {"ok": True}),
        ({"action": "dismiss", "id": "1-0"}, {"ok": True}),
        ({"action": "add-term", "id": "t9"}, {"ok": False, "error": "no such term"}),
        ({"action": "apply", "id": "9-9"}, {"ok": False, "error": "no such proposal"}),
        ({"action": "apply-rule", "id": "r9"}, {"ok": False, "error": "no such rule"}),
        ({"action": "dismiss-rule", "id": "r9"}, {"ok": False, "error": "no such rule"}),
        ({"action": "remove-rule", "id": "r9"}, {"ok": False, "error": "no such rule"}),
        ({"action": "zap", "id": "use-airflow"}, {"ok": False, "error": "unknown action zap"}),
        ({}, {"ok": False, "error": "unknown action "}),
    ],
)
def test_each_click_is_answered_ok_or_with_its_reason(api: TestClient, body: dict[str, str], answer: Any) -> None:
    write("drafts.json", {"use-airflow": DRAFT})
    write("proposals.json", [{"id": "1-0", "action": "delete", "targets": ["x"], "reason": "unused", "status": "open"}])
    assert api.post("/api/playbooks/act", json=body).json() == answer
    statuses = (read("drafts.json")["use-airflow"]["status"], read("proposals.json")[0]["status"])
    assert statuses == {"discard": ("discarded", "open"), "dismiss": ("ready", "dismissed")}.get(
        body.get("action", ""), ("ready", "open")
    )


# ---------- GET /api/playbooks/library and /api/playbooks/library/read ----------


def skill(slug: str, description: str = "", body: str = "") -> Path:
    f = paths.skills_dir() / slug / "SKILL.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f"---\nname: {slug}\ndescription: {description}\n---\n{body}\n")
    return f


def library_slugs(api: TestClient, q: str = "") -> list[str]:
    return [x["slug"] for x in api.get("/api/playbooks/library", params={"q": q}).json()["items"]]


def test_the_library_gives_the_best_matches_and_how_many_playbooks_it_holds(api: TestClient) -> None:
    skill("deploy-check", "checks a release before it goes out")
    skill("cron-fix", "moves a cron job to Airflow")
    assert api.get("/api/playbooks/library?q=release").json() == {
        "total": 2,
        "items": [
            {"slug": "deploy-check", "name": "deploy-check", "description": "checks a release before it goes out"}
        ],
    }
    assert api.get("/api/playbooks/library?q=&n=").json()["items"] == [  # blank: the first by name
        {"slug": "cron-fix", "name": "cron-fix", "description": "moves a cron job to Airflow"},
        {"slug": "deploy-check", "name": "deploy-check", "description": "checks a release before it goes out"},
    ]


@pytest.mark.parametrize(("n", "rows"), [("", 50), ("0", 1), ("-3", 1), ("7", 7), ("200", 200), ("201", 200)])
def test_the_library_gives_n_rows_50_unless_asked_and_never_fewer_than_1_or_more_than_200(
    api: TestClient, n: str, rows: int
) -> None:
    for i in range(205):
        skill(f"s{i:03}", "a skill")
    r = api.get(f"/api/playbooks/library?n={n}").json()
    assert (r["total"], len(r["items"])) == (205, rows)


def test_reading_a_library_playbook_gives_its_whole_skill_md(api: TestClient) -> None:
    f = skill("deploy-check", "checks a release", body="1. <b>run</b> the checks")
    r = api.get("/api/playbooks/library/read?slug=deploy-check")
    assert (r.status_code, r.json()) == (200, {"slug": "deploy-check", "text": f.read_text()})


@pytest.mark.parametrize(
    ("folder", "plain"),
    [
        ("Pdf_Tools", "pdftools"),
        ("my.dotted", "mydotted"),
        ("two words", "twowords"),
        ("Upper-Case", "upper-case"),
        ("café-notes", "caf-notes"),
    ],
)
def test_reading_the_slug_the_library_lists_gives_that_playbook_whatever_its_folder_is_named(
    api: TestClient, folder: str, plain: str
) -> None:
    f = skill(folder, "fills and merges pdf forms")
    if not (paths.skills_dir() / plain).exists():  # on a case-insensitive disk, upper-case is Upper-Case
        skill(plain, "another playbook")
    assert library_slugs(api, "merges") == [folder]
    r = api.get("/api/playbooks/library/read", params={"slug": folder})
    assert (r.status_code, r.json()) == (200, {"slug": folder, "text": f.read_text()})


@pytest.mark.parametrize(
    ("slug", "why"),
    [
        ("", "no playbook"),
        ("nope", "no playbook"),
        ("file-linked", "refusing file-linked: its SKILL.md links out of its folder"),
        ("loop", f"cannot read loop: {os.strerror(errno.ELOOP)}"),
    ],
)
def test_reading_an_unknown_unreadable_or_linked_out_playbook_is_a_404(
    api: TestClient, tmp_path: Path, slug: str, why: str
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "SKILL.md").write_text("---\nname: mine\n---\nnot the library's to show\n")
    paths.skills_dir().mkdir(parents=True)
    (paths.skills_dir() / "file-linked").mkdir()
    (paths.skills_dir() / "file-linked" / "SKILL.md").symlink_to(outside / "SKILL.md")
    (paths.skills_dir() / "loop").symlink_to(paths.skills_dir() / "loop", target_is_directory=True)
    r = api.get("/api/playbooks/library/read", params={"slug": slug})
    assert r.status_code == 404
    assert why in r.json()["error"]  # the library's own answer, not the 404 of a path no route takes
    assert "not the library's to show" not in r.text


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_reading_a_playbook_that_may_not_be_read_is_a_404(api: TestClient) -> None:
    f = skill("mine", "kept to myself")
    f.chmod(0)
    try:
        r = api.get("/api/playbooks/library/read", params={"slug": "mine"})
    finally:
        f.chmod(0o644)
    assert (r.status_code, r.json()["error"]) == (404, f"cannot read mine: {os.strerror(errno.EACCES)}")


def test_a_playbook_folder_that_is_a_link_is_listed_and_read(api: TestClient, tmp_path: Path) -> None:
    shared = tmp_path / "deploy-check"
    shared.mkdir()
    (shared / "SKILL.md").write_text("---\nname: deploy-check\ndescription: checks a release\n---\n1. run it\n")
    paths.skills_dir().mkdir(parents=True)
    (paths.skills_dir() / "deploy-check").symlink_to(shared, target_is_directory=True)
    assert library_slugs(api, "release") == ["deploy-check"]
    r = api.get("/api/playbooks/library/read", params={"slug": "deploy-check"})
    assert (r.status_code, r.json()) == (200, {"slug": "deploy-check", "text": (shared / "SKILL.md").read_text()})


def test_a_skill_this_app_installs_or_archives_shows_in_the_library_at_once(api: TestClient) -> None:
    assert library_slugs(api) == []  # searched this minute: the next search does not rescan the folder by itself
    write("drafts.json", {"use-airflow": DRAFT})
    draft_skill("use-airflow", f"---\nname: use-airflow\ndescription: trigger the DAG, not cron\n---\n{pb.MARK}\n")
    assert api.post("/api/playbooks/act", json={"action": "install", "id": "use-airflow"}).json() == {"ok": True}
    assert library_slugs(api, "DAG") == ["use-airflow"]
    hand = [{"path": "~/.claude/skills/by-hand/SKILL.md", "content": "---\nname: by-hand\ndescription: mine\n---\n"}]
    assert api.post("/api/install", json={"slug": "by-hand", "files": hand}).json()["ok"]
    assert library_slugs(api) == ["by-hand", "use-airflow"]
    write(
        "proposals.json",
        [{"id": "p1", "action": "delete", "targets": ["use-airflow"], "reason": "x", "status": "open"}],
    )
    assert api.post("/api/playbooks/act", json={"action": "apply", "id": "p1"}).json() == {"ok": True}
    assert library_slugs(api) == ["by-hand"]


def test_a_library_that_cannot_refresh_never_fails_the_click_that_wrote_the_skill(
    api: TestClient, sandbox: Sandbox
) -> None:
    (sandbox.data / "library.db").parent.mkdir(parents=True, exist_ok=True)
    (sandbox.data / "library.db").write_text("not a database")
    write("drafts.json", {"use-airflow": DRAFT})
    draft_skill("use-airflow", "the draft")
    assert api.post("/api/playbooks/act", json={"action": "install", "id": "use-airflow"}).json() == {"ok": True}
    hand = [{"path": "~/.claude/skills/by-hand/SKILL.md", "content": "by hand"}]
    assert api.post("/api/install", json={"slug": "by-hand", "files": hand}).json()["ok"]
    assert (paths.skills_dir() / "by-hand" / "SKILL.md").read_text() == "by hand"
    assert api.get("/api/playbooks/library").status_code == 500
