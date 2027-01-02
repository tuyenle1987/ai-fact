"""How a run flows, end to end: `ai-fact run` as launchd starts it, the orchestrator and the playbooks job as
child processes, and every claude call answered by the fake. Each run writes only into the sandbox."""

import json
import socket
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import Sandbox
from tests.integration.helpers import AI_FACT, ai_fact


def spec(sandbox: Sandbox, slug: str, body: dict[str, Any]) -> None:
    (sandbox.data / "runs").mkdir(parents=True, exist_ok=True)
    (sandbox.data / "runs" / f"{slug}.json").write_text(json.dumps(body))


def runs_log(sandbox: Sandbox) -> list[dict[str, Any]]:
    rows = [json.loads(ln) for ln in (sandbox.data / "runs.jsonl").read_text().splitlines()]
    return [{k: v for k, v in r.items() if k != "at"} for r in rows]


def test_a_workflow_runs_as_a_team(sandbox: Sandbox) -> None:
    (sandbox.home / ".claude" / "agents").mkdir(parents=True)
    (sandbox.home / ".claude" / "agents" / "dev.md").write_text("You are dev, a careful developer.")
    dev = {"who": "a1", "name": "dev", "do": "fix the bug", "agentFile": "~/.claude/agents/dev.md", "model": "sonnet"}
    dev |= {"effort": "high", "tools": ["Bash(ai-fact memory *)"]}
    spec(sandbox, "fix-bugs", {"kind": "workflow", "steps": [dev, {"who": "a2", "name": "rev", "do": "review it"}]})

    r = ai_fact("run", "fix-bugs", "PROJ-5")
    log = (sandbox.data / "logs" / "fix-bugs__PROJ-5.log").read_text()
    assert r.returncode == 0, log
    assert r.stdout == ""  # launchd's run: everything goes to the ticket's log
    assert log.startswith("=== run fix-bugs PROJ-5 "), log
    assert log.endswith("=== end: done ===\n"), log
    for line in (
        "=== step 1 [dev] ===",
        "=== step 2 [rev] ===",
        "=== team meeting in the square ===",
        "workflow fix-bugs on PROJ-5: done",
    ):
        assert line in log, (line, log)

    sessions = json.loads((sandbox.data / "runs" / "agent-sessions.json").read_text())
    assert set(sessions) == {"dev", "rev"}
    calls = [c["argv"] for c in sandbox.claude_calls() if c["argv"] != ["--version"]]  # asked once, first
    first, second = calls[0], calls[1]
    assert first[:6] == ["-p", "--model", "sonnet", "--effort", "high", "--restricted"]
    assert first[first.index("--session-id") + 1] == sessions["dev"]
    assert "--allowedTools" in first
    assert first[first.index("--append-system-prompt") + 1] == "You are dev, a careful developer."
    assert second[second.index("--session-id") + 1] == sessions["rev"]
    assert "--append-system-prompt" not in second
    assert f"[dev] fake reply (session {sessions['dev']})" in second[-1], "step 1's result is handed to step 2"
    meeting = [c for c in calls if "--fork-session" in c]
    assert len(meeting) == 4  # 2 agents x 2 rounds
    assert all("--no-session-persistence" in c for c in meeting)
    assert {c[c.index("--resume") + 1] for c in meeting} == set(sessions.values())
    notes = [c for c in sandbox.claude_calls() if "--json-schema" in c["argv"]]
    assert len(notes) == 1
    assert "fake reply" in notes[0]["stdin"], "the note-taker hears the meeting"
    assert all(Path(c["cwd"]).resolve() == sandbox.data.resolve() for c in sandbox.claude_calls())

    props = json.loads((sandbox.data / "playbooks" / "proposals.json").read_text())
    assert [(p["action"], p["targets"], p["status"]) for p in props] == [("learn", ["read-the-run-log-first"], "open")]
    assert not (sandbox.home / ".claude" / "skills" / "read-the-run-log-first").exists(), "written before approval"
    assert runs_log(sandbox) == [{"slug": "fix-bugs", "key": "PROJ-5", "status": "done", "kind": "workflow"}]
    steps = [json.loads(ln) for ln in (sandbox.data / "runs" / "progress.jsonl").read_text().splitlines()]
    assert [(s["step"], s["who"], s["status"]) for s in steps if s["status"] != "meeting"] == [
        (1, "dev", "running"),
        (2, "rev", "running"),
        (2, "done", "done"),
    ]
    assert "[fix-bugs PROJ-5] step 1: fix the bug" in ai_fact("memory", "recall", "dev").stdout


def test_a_human_step_stops_the_run_and_a_rerun_continues_after_it(sandbox: Sandbox) -> None:
    steps = [
        {"who": "a1", "name": "dev", "do": "fix it"},
        {"who": "human", "name": "human", "do": "merge the PR"},
        {"who": "a2", "name": "rev", "do": "check the deploy"},
    ]
    spec(sandbox, "ship", {"kind": "workflow", "steps": steps})
    log = sandbox.data / "logs" / "ship__PROJ-6.log"

    first = ai_fact("run", "ship", "PROJ-6")
    assert first.returncode == 1, log.read_text()
    assert "NEEDS YOU at step 2: merge the PR  (do it, then re-run: ai-fact run ship PROJ-6)" in log.read_text()
    assert log.read_text().endswith("=== end: stopped ===\n")
    assert json.loads((sandbox.data / "runs" / "ship__PROJ-6.state.json").read_text())["i"] == 2

    again = ai_fact("run", "ship", "PROJ-6")
    second = log.read_text().split("=== end: stopped ===\n", 1)[1]
    assert again.returncode == 0, second
    assert "(resuming ship PROJ-6 at step 3)" in second
    assert "=== step 3 [rev] ===" in second
    assert "=== step 1 [dev] ===" not in second
    assert second.endswith("=== end: done ===\n")
    assert not (sandbox.data / "runs" / "ship__PROJ-6.state.json").exists()
    assert [r["status"] for r in runs_log(sandbox)] == ["needs-you", "done"]


def test_a_watcher_runs_its_skill_in_one_session(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    skill = sandbox.home / ".claude" / "skills" / "watch-prs" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: watch-prs\n---\nCheck the open PRs.\n")
    spec(
        sandbox,
        "watch-prs",
        {
            "kind": "playbook",
            "skillPath": "~/.claude/skills/watch-prs/SKILL.md",
            "model": "sonnet",
            "prompt": "Check the PRs on KEY.",
            "tools": ["Bash(ai-fact connector github *)"],
            "agent": "pr-watcher",
        },
    )
    monkeypatch.setenv("AI_FACT_CONTEXT", "only the urgent ones")  # the UI's "Run it on" box

    r = ai_fact("run", "watch-prs", "PROJ-7")
    log = (sandbox.data / "logs" / "watch-prs__PROJ-7.log").read_text()
    assert r.returncode == 0, log
    for line in ("Reading the sources.\n", '→ Bash {"command": "ls"}\n', "  ← a.txt\n"):
        assert line in log, (line, log)
    assert log.endswith("=== end: done ===\n")
    prompt = "Check the PRs on PROJ-7.\n\nRun it on: only the urgent ones"
    [call] = sandbox.claude_calls()
    assert call["argv"] == [
        *["-p", "--model", "sonnet", "--restricted", "--tools", "Bash", "--permission-mode", "dontAsk"],
        *["--allowedTools", "Bash(ai-fact connector github *)", "--output-format", "stream-json", "--verbose"],
        *["--append-system-prompt", skill.read_text(), prompt],
    ]
    [report] = (sandbox.data / "logs").glob("watch-prs-*.md")
    assert report.read_text() == f"fake report on: {prompt[:60]}"
    [line] = runs_log(sandbox)
    assert line == {
        "slug": "watch-prs",
        "key": "PROJ-7",
        "status": "done",
        "kind": "playbook",
        "session": line["session"],
    }
    assert (sandbox.data / ".fake-claude" / "sessions" / f"{line['session']}.jsonl").exists(), "the session it saved"
    assert "fake report on: Check the PRs" in ai_fact("memory", "recall", "pr-watcher").stdout


def test_a_skill_outside_the_skills_folder_is_refused(sandbox: Sandbox) -> None:
    secret = sandbox.home / "notes.md"
    secret.write_text("private")
    spec(sandbox, "sneaky", {"kind": "playbook", "skillPath": str(secret), "prompt": "go"})
    r = ai_fact("run", "sneaky")
    log = (sandbox.data / "logs" / "sneaky.log").read_text()
    assert r.returncode == 2
    assert "refusing skillPath outside" in log
    assert log.endswith("=== end: failed ===\n")
    assert sandbox.claude_calls() == []


def test_a_pipeline_run_starts_the_playbooks_job(sandbox: Sandbox) -> None:
    spec(sandbox, "discover", {"kind": "pipeline", "job": "discover"})
    r = ai_fact("run", "discover")
    log = (sandbox.data / "logs" / "discover.log").read_text()
    assert r.returncode == 0, log
    assert "scan: 0 session logs, 0 new stuck moments" in log
    assert log.endswith("=== end: done ===\n")
    assert (sandbox.data / "playbooks" / "state.json").is_file()


def test_no_run_spec_fails_with_its_reason(sandbox: Sandbox) -> None:
    r = ai_fact("run", "missing")
    log = (sandbox.data / "logs" / "missing.log").read_text()
    assert r.returncode == 2
    assert "no run-spec for missing — install it from the UI first\n=== end: failed ===\n" in log


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


def test_serve_starts_the_page_and_api_on_localhost(sandbox: Sandbox) -> None:
    port = free_port()
    argv, env = [AI_FACT, "serve", "--port", str(port)], sandbox.env(PYTHONUNBUFFERED="1")  # its banner, before SIGTERM
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    try:
        for _ in range(100):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1) as res:
                    assert json.loads(res.read()) == {"ok": True}
                    break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("the server never answered /api/ping")
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as res:
            assert res.status == 200
            assert "<html" in res.read().decode().lower()
    finally:
        p.terminate()
        out = p.communicate(timeout=10)[0]
    assert out.startswith(f"ai-fact on http://localhost:{port}  (ctrl-C to stop)")
    assert (sandbox.data / "runs").is_dir()
    assert (sandbox.data / "logs").is_dir()


def test_a_module_in_the_callers_folder_cannot_shadow_ours(sandbox: Sandbox, tmp_path: Path) -> None:
    here = tmp_path / "some-repo"
    here.mkdir()
    marker = tmp_path / "shadowed"
    (here / "uuid.py").write_text(f"open({str(marker)!r}, 'w').close()\nraise SystemExit('shadowed')\n")
    spec(sandbox, "fix-bugs", {"kind": "workflow", "steps": [{"who": "a1", "name": "dev", "do": "fix it"}]})
    r = ai_fact("run", "fix-bugs", "PROJ-9", cwd=here)  # the orchestrator child imports uuid
    assert r.returncode == 0, (sandbox.data / "logs" / "fix-bugs__PROJ-9.log").read_text()
    assert not marker.exists()
