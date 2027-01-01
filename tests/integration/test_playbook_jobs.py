"""Discovery and pruning as launchd runs them: `ai-fact playbooks <job>` in a child process, every claude
call answered by the fake from the real prompts (tests/unit/test_playbooks_jobs.py answers them in-process instead)."""

import json

from ai_fact import paths
from ai_fact import playbooks as pb
from tests.conftest import Sandbox
from tests.fakes.sessions import session
from tests.integration.helpers import ai_fact


def test_discover_drafts_a_playbook_and_prune_proposes_removing_it(sandbox: Sandbox) -> None:
    projects = paths.projects_dir() / "p"
    projects.mkdir(parents=True)
    (projects / "a.jsonl").write_text(session("sessa", "ran the cron"))
    (projects / "b.jsonl").write_text(session("sessb", "kicked off the cron job"))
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
    assert (r.returncode, r.stderr) == (1, "usage: ai-fact playbooks discover | prune\n")
    r = ai_fact("playbooks", "prune")
    assert r.returncode == 0
    assert "nothing installed by discovery yet: nothing to prune" in r.stdout
