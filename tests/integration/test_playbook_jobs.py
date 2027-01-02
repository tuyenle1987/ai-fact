"""Discovery and pruning as launchd runs them: `ai-fact playbooks <job>` in a child process, every claude
call answered by the fake from the real prompts (tests/unit/test_playbooks_jobs.py answers them in-process instead).
And `ai-fact playbooks read <slug>` in a child process, as a step's agent runs it."""

import json
import subprocess
from pathlib import Path

import pytest

from ai_fact import paths
from ai_fact import playbooks as pb
from tests.conftest import Sandbox
from tests.fakes.sessions import session
from tests.integration.helpers import AI_FACT, ai_fact


def test_discover_drafts_a_playbook_and_prune_proposes_removing_it(sandbox: Sandbox) -> None:
    projects = paths.projects_dir() / "p"
    projects.mkdir(parents=True)
    (projects / "a.jsonl").write_text(session("sessa", "ran the cron"))
    (projects / "b.jsonl").write_text(session("sessb", "kicked off the cron job", day="2099-01-02"))
    (paths.skills_dir() / "hand-made").mkdir(parents=True)
    (paths.skills_dir() / "hand-made" / "SKILL.md").write_text(
        "---\nname: hand-made\ndescription: mine\n---\nby hand\n"
    )

    r = ai_fact("playbooks", "discover")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "scan: 2 session logs, 4 new stuck moments (2 pushback, 2 questions)" in r.stdout
    [d] = pb.summary()["drafts"]
    assert (d["slug"], d["pass"], d["total"], d["patched"], d["seen"], d["sessions"]) == (
        "use-airflow-not-cron",
        4,
        4,
        True,
        2,
        2,
    )
    schemas = [c for c in sandbox.claude_calls() if "--json-schema" in c["argv"]]
    assert all("--no-session-persistence" in c["argv"] and "--tools" in c["argv"] for c in schemas)
    assert pb.act("install", "use-airflow-not-cron")["ok"]

    r = ai_fact("playbooks", "prune")
    assert r.returncode == 0, r.stdout + r.stderr
    props = pb.summary()["proposals"]
    assert [(p["action"], p["targets"]) for p in props] == [("delete", ["use-airflow-not-cron"])]
    assert (paths.skills_dir() / "use-airflow-not-cron" / "SKILL.md").exists(), "pruning waits for a person"
    assert json.loads((paths.playbooks_dir() / "state.json").read_text())["files"]


def test_an_unknown_job_and_nothing_to_prune(sandbox: Sandbox) -> None:
    r = ai_fact("playbooks", "bogus")
    assert (r.returncode, r.stderr) == (1, "usage: ai-fact playbooks discover | prune | read <slug>\n")
    r = ai_fact("playbooks", "prune")
    assert r.returncode == 0
    assert "nothing installed by discovery yet: nothing to prune" in r.stdout


# ---------- ai-fact playbooks read ----------


def skill(slug: str) -> Path:
    f = paths.skills_dir() / slug / "SKILL.md"
    f.parent.mkdir(parents=True)
    f.write_text(f"---\nname: {slug}\ndescription: checks a release\n---\n1. run the checks\n")
    return f


def test_read_prints_a_library_playbooks_skill_md() -> None:
    f = skill("deploy-check")
    r = ai_fact("playbooks", "read", "deploy-check")
    assert (r.returncode, r.stdout, r.stderr) == (0, f.read_text(), "")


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
def test_read_prints_the_playbook_of_the_slug_the_library_lists_whatever_its_folder_is_named(
    folder: str, plain: str
) -> None:
    f = skill(folder)
    if not (paths.skills_dir() / plain).exists():  # on a case-insensitive disk, upper-case is Upper-Case
        skill(plain)
    r = ai_fact("playbooks", "read", folder)
    assert (r.returncode, r.stdout, r.stderr) == (0, f.read_text(), "")


@pytest.mark.parametrize(
    ("slug", "said"),
    [
        ("nope", "no playbook nope in the library"),
        ("linked", "refusing linked: its SKILL.md is outside the skills folder"),
        ("two words", "no playbook two words in the library"),  # the slug as given
        ("no\nsuch", "no playbook 'no\\nsuch' in the library"),  # still one line
    ],
)
def test_read_of_an_unknown_playbook_or_one_outside_the_skills_folder_says_so_in_one_line_and_exits_1(
    tmp_path: Path, slug: str, said: str
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "SKILL.md").write_text("---\nname: mine\n---\nnot the library's to show\n")
    skill("deploy-check")
    (paths.skills_dir() / "linked").symlink_to(outside, target_is_directory=True)
    r = ai_fact("playbooks", "read", slug)
    assert (r.returncode, r.stdout, r.stderr) == (1, "", f"{said}\n")


def test_read_answers_at_once_while_a_discovery_holds_the_job_lock() -> None:
    f = skill("deploy-check")
    with pb.locked("job"):  # this process holds it, as a discovery run can for many minutes
        # a read that waited for the lock would still be waiting here: subprocess.run raises TimeoutExpired
        r = subprocess.run([AI_FACT, "playbooks", "read", "deploy-check"], capture_output=True, text=True, timeout=30)
    assert (r.returncode, r.stdout, r.stderr) == (0, f.read_text(), "")
