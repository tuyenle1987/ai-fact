"""runner.py: `ai-fact run <slug> [KEY]` in this process. Which run a log shows and whether it is still going,
the refusals, the hand-offs to the orchestrator and the playbook jobs, and a watcher's one claude session."""

import json
import os
import re
import sqlite3
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from ai_fact import memory, runner
from tests.conftest import Sandbox, script


def ev(*content: dict[str, object], kind: str = "assistant") -> str:
    return json.dumps({"type": kind, "message": {"content": list(content)}}) + "\n"


@pytest.mark.parametrize(
    ("line", "printed"),
    [
        (ev({"type": "text", "text": "  Reading the sources.  "}), "Reading the sources.\n"),
        (ev({"type": "text", "text": "   "}), ""),
        (ev({"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}), '→ Bash {"command": "ls"}\n'),
        (ev({"type": "tool_result", "content": "a.txt\nb.txt"}, kind="user"), "  ← a.txt\n"),
        (ev({"type": "tool_result", "content": [{"type": "text", "text": "x"}, "skip"]}, kind="user"), "  ← x\n"),
        (ev({"type": "tool_result", "content": None}, kind="user"), "  ← \n"),
        (json.dumps({"type": "result", "result": "done"}) + "\n", ""),
    ],
)
def test_show_prints_one_readable_line_per_event(line: str, printed: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert runner.show(line) == json.loads(line)
    assert capsys.readouterr().out == printed


@pytest.mark.parametrize("line", ["not json: a warning\n", "[1, 2]\n"])
def test_show_passes_other_lines_through(line: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert runner.show(line) is None
    assert capsys.readouterr().out == line


def test_a_tool_input_is_cut_at_300_characters(capsys: pytest.CaptureFixture[str]) -> None:
    runner.show(ev({"type": "tool_use", "name": "Bash", "input": {"command": "x" * 500}}))
    assert capsys.readouterr().out == "→ Bash " + json.dumps({"command": "x" * 500})[:300] + "\n"


# ---------- is a run still going? ----------


@pytest.fixture
def logs(sandbox: Sandbox) -> Path:
    d = sandbox.data / "logs"
    d.mkdir(parents=True)
    return d


@pytest.fixture
def dead_pid() -> int:
    p = subprocess.Popen(["true"])
    p.wait()
    return p.pid


OLD_RUN = "=== run x - 2098 pid=1 ===\nold\n=== end: failed ===\n"


@pytest.mark.parametrize(
    ("body", "want"),
    [
        pytest.param("=== run x - 2099 pid={me} ===\nworking\n", True, id="its runner is alive"),
        pytest.param("=== run x - 2099 pid={me} ===\nworking\n=== end: done ===\n", False, id="it logged its end"),
        pytest.param("=== run x - 2099 pid={dead} ===\nworking\n", False, id="died with no end line"),
        pytest.param("=== run x - 2099 ===\nworking\n", None, id="from before pids were logged"),
    ],
)
def test_the_logs_last_run_its_end_line_and_its_runners_pid_decide_it(
    logs: Path, dead_pid: int, body: str, want: bool | None
) -> None:
    (logs / "x.log").write_text(OLD_RUN + body.format(me=os.getpid(), dead=dead_pid))
    block, live = runner.latest_run("x")
    assert live is want, (body, live, block)
    assert block.startswith("=== run x - 2099"), block


def test_a_runner_this_user_cannot_signal_counts_as_alive(logs: Path) -> None:
    (logs / "x.log").write_text("=== run x - 2099 pid=1 ===\nworking\n")  # pid 1 belongs to the system
    assert runner.latest_run("x") == ("=== run x - 2099 pid=1 ===\nworking\n", True)


def test_each_ticket_has_its_own_log_and_an_old_shared_log_is_still_read(logs: Path) -> None:
    (logs / "w__PROJ-1.log").write_text(f"=== run w PROJ-1 2099 pid={os.getpid()} ===\nmine\n")
    (logs / "w.log").write_text(
        "=== run w PROJ-2 2098 pid=1 ===\nold, from before per-ticket logs\n=== end: done ===\n"
    )
    assert runner.latest_run("w", "PROJ-1") == (f"=== run w PROJ-1 2099 pid={os.getpid()} ===\nmine\n", True)
    assert runner.latest_run("w", "PROJ-2")[0].startswith("=== run w PROJ-2 2098"), "an old ticket run is still found"


def test_in_a_shared_log_each_ticket_finds_its_own_newest_run(logs: Path) -> None:
    (logs / "w.log").write_text(
        "=== run w PROJ-1 2098 pid=1 ===\nfirst\n=== end: done ===\n"
        "=== run w PROJ-2 2098 pid=1 ===\nother\n=== end: failed ===\n"
        "=== run w PROJ-1 2099 pid=1 ===\nsecond\n=== end: done ===\n"
    )
    assert runner.latest_run("w", "PROJ-1") == ("=== run w PROJ-1 2099 pid=1 ===\nsecond\n=== end: done ===\n", False)
    assert runner.latest_run("w", "PROJ-2")[0] == "=== run w PROJ-2 2098 pid=1 ===\nother\n=== end: failed ===\n"
    assert runner.latest_run("w", "PROJ-3") == ("", None)


def test_no_log_or_no_run_markers(logs: Path) -> None:
    assert runner.latest_run("x") == ("", None)
    (logs / "x.log").write_text("a report from an old run\n")
    assert runner.latest_run("x") == ("a report from an old run\n", None), "no key: the whole log"
    assert runner.latest_run("x", "PROJ-1") == ("", None)


# ---------- the command ----------


@pytest.fixture
def terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run as if typed in a terminal: own_log would point this process's stdout at the run's log."""
    monkeypatch.setattr(runner, "own_log", lambda slug, key="": None)


def run(*argv: str) -> Any:
    with pytest.raises(SystemExit) as e:
        runner.main(list(argv))
    return e.value.code


@dataclass
class Children:
    """The `ai-fact <command>` children a run starts, each answered with rc."""

    calls: list[tuple[str, ...]] = field(default_factory=list)
    rc: int = 0

    def __call__(self, *argv: str) -> int:
        self.calls.append(argv)
        return self.rc


@pytest.fixture
def children(monkeypatch: pytest.MonkeyPatch) -> Children:
    c = Children()
    monkeypatch.setattr(runner, "run_ai_fact", c)
    return c


def test_the_command_needs_a_slug(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as e:
        runner.main([])
    assert (e.value.code, capsys.readouterr().out) == (2, "usage: ai-fact run <slug> [TICKET_KEY]\n")


@pytest.mark.usefixtures("terminal")
def test_a_ticket_already_running_is_refused_from_a_terminal_too(logs: Path) -> None:
    (logs / "w__PROJ-1.log").write_text(f"=== run w PROJ-1 2099 pid={os.getpid()} ===\nmine\n")
    with pytest.raises(SystemExit) as e:  # the same ticket from a terminal (`ai-fact run`), which skips the server
        runner.main(["w", "PROJ-1"])
    assert "already running" in str(e.value.code), e.value.code
    assert e.value.code == "PROJ-1 is already running in w"
    assert (logs / "w__PROJ-1.log").read_text() == f"=== run w PROJ-1 2099 pid={os.getpid()} ===\nmine\n"


@pytest.mark.usefixtures("terminal")
def test_a_finished_ticket_runs_again(logs: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (logs / "w__PROJ-1.log").write_text(f"=== run w PROJ-1 2099 pid={os.getpid()} ===\nmine\n=== end: done ===\n")
    assert run("w", "PROJ-1") == 2
    out = capsys.readouterr().out
    assert out.startswith("=== run w PROJ-1 ")
    assert f" pid={os.getpid()} ===\n" in out
    assert out.endswith("no run-spec for w — install it from the UI first\n=== end: failed ===\n")


@pytest.mark.usefixtures("terminal")
def test_discovery_already_running_is_skipped_quietly(
    sandbox: Sandbox, logs: Path, children: Children, capsys: pytest.CaptureFixture[str]
) -> None:
    sandbox.spec("playbook-miner", {"kind": "pipeline", "job": "discover"})
    (logs / "playbook-miner.log").write_text(f"=== run playbook-miner - 2099 pid={os.getpid()} ===\nscan\n")
    assert run("playbook-miner") == 0
    assert (children.calls, capsys.readouterr().out) == ([], "")


@pytest.mark.usefixtures("terminal")
@pytest.mark.parametrize(("rc", "status"), [(0, "done"), (1, "stopped")])
def test_a_workflow_with_steps_hands_off_to_the_orchestrator(
    sandbox: Sandbox, children: Children, capsys: pytest.CaptureFixture[str], rc: int, status: str
) -> None:
    sandbox.spec("fix", {"kind": "workflow", "steps": [{"who": "a1", "name": "dev", "do": "fix"}]})
    children.rc = rc
    assert run("fix", "PROJ-1") == rc
    assert run("fix") == rc
    assert children.calls == [("orchestrate", "fix", "PROJ-1"), ("orchestrate", "fix")]
    assert capsys.readouterr().out.endswith(f"=== end: {status} ===\n")


@pytest.mark.usefixtures("terminal")
@pytest.mark.parametrize(("rc", "status"), [(0, "done"), (3, "failed")])
def test_a_pipeline_starts_its_playbooks_job(
    sandbox: Sandbox, children: Children, capsys: pytest.CaptureFixture[str], rc: int, status: str
) -> None:
    sandbox.spec("playbook-pruner", {"kind": "pipeline", "job": "prune"})
    children.rc = rc
    assert run("playbook-pruner") == rc
    assert children.calls == [("playbooks", "prune")]
    assert capsys.readouterr().out.endswith(f"=== end: {status} ===\n")


def test_a_child_command_runs_this_python_in_the_data_dir(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    got: list[tuple[list[str], Any]] = []
    monkeypatch.setattr(
        runner.subprocess, "run", lambda argv, cwd: got.append((argv, cwd)) or subprocess.CompletedProcess(argv, 4)
    )
    assert runner.run_ai_fact("orchestrate", "fix", "PROJ-1") == 4
    assert got == [([sys.executable, "-m", "ai_fact", "orchestrate", "fix", "PROJ-1"], sandbox.data)]


@pytest.fixture
def secret(sandbox: Sandbox) -> Path:
    f = sandbox.home / "notes.md"
    f.write_text("private")
    return f


@pytest.mark.usefixtures("terminal")
@pytest.mark.parametrize("where", ["outside", "dot-dot", "symlink"])
def test_a_skill_outside_the_skills_folder_is_never_read(
    sandbox: Sandbox, secret: Path, where: str, capsys: pytest.CaptureFixture[str]
) -> None:
    skills = sandbox.home / ".claude" / "skills"
    (skills / "link").mkdir(parents=True)
    (skills / "link" / "SKILL.md").symlink_to(secret)
    path = {
        "outside": str(secret),
        "dot-dot": "~/.claude/skills/../../notes.md",
        "symlink": "~/.claude/skills/link/SKILL.md",
    }
    sandbox.spec("sneaky", {"kind": "playbook", "skillPath": path[where], "prompt": "go"})
    assert run("sneaky") == 2
    out = capsys.readouterr().out
    assert f"refusing skillPath outside {skills.resolve()}: {secret.resolve()}\n=== end: failed ===\n" in out
    assert sandbox.claude_calls() == []


@pytest.fixture
def watcher(sandbox: Sandbox) -> dict[str, Any]:
    skill = sandbox.home / ".claude" / "skills" / "watch-prs" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: watch-prs\n---\nCheck the PRs of KEY.\n")
    spec = {
        "kind": "playbook",
        "skillPath": "~/.claude/skills/watch-prs/SKILL.md",
        "prompt": "Check KEY, then KEY again.",
        "model": "sonnet",
        "tools": ["Bash(ai-fact connector github *)", "--dangerously-skip-permissions", 7],
        "agent": "pr-watcher",
    }
    sandbox.spec("watch-prs", spec)
    return spec


def runs_log(sandbox: Sandbox) -> list[dict[str, Any]]:
    return [
        {k: v for k, v in json.loads(ln).items() if k != "at"}
        for ln in (sandbox.data / "runs.jsonl").read_text().splitlines()
    ]


@pytest.mark.usefixtures("terminal", "watcher")
def test_a_watcher_runs_its_skill_on_the_ticket_with_last_weeks_memory(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    memory.remember("pr-watcher", "PR 12 was stale", {"key": "PROJ-6"}, kind="output")
    monkeypatch.setenv("AI_FACT_CONTEXT", "only the urgent ones")  # the UI's "Run it on" box
    assert run("watch-prs", "PROJ-7") == 0
    assert "AI_FACT_CONTEXT" not in os.environ, "read once, not handed on to claude"
    [call] = sandbox.claude_calls()
    argv = call["argv"]
    prompt = "Check PROJ-7, then PROJ-7 again.\n\nRun it on: only the urgent ones"
    assert argv[-1] == f"Your recent work (last 7 days):\n- [output PROJ-6] PR 12 was stale\n\n{prompt}"
    assert argv[argv.index("--allowedTools") + 1 : argv.index("--output-format")] == [
        "Bash(ai-fact connector github *)"
    ]
    assert argv[argv.index("--append-system-prompt") + 1] == "---\nname: watch-prs\n---\nCheck the PRs of KEY.\n"
    out = capsys.readouterr().out
    assert "Reading the sources.\n" in out
    assert out.endswith("=== end: done ===\n")
    [line] = runs_log(sandbox)
    assert line == {
        "slug": "watch-prs",
        "key": "PROJ-7",
        "status": "done",
        "kind": "playbook",
        "session": line["session"],
    }
    assert (sandbox.data / ".fake-claude" / "sessions" / f"{line['session']}.jsonl").exists(), "the session it saved"
    [report] = (sandbox.data / "logs").glob("watch-prs-*.md")
    assert report.read_text().startswith("fake report on: Your recent work")
    recalled = [(r["kind"], r["text"][:15]) for r in memory.recall("pr-watcher", k=5)["results"]]
    assert recalled[:2] == [("output", "fake report on:"), ("input", "Your recent wor")]
    assert memory.recall("__system__")["results"][0]["text"] == report.read_text(), "a watcher's report is indexed"


@pytest.mark.usefixtures("terminal", "watcher")
def test_the_runs_line_names_the_session_the_streams_first_event_carrying_one_named(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    events = [
        {"type": "system", "subtype": "hook"},
        {"type": "system", "subtype": "init", "session_id": 7},
        {"type": "system", "subtype": "init", "session_id": "s-first"},
        {"type": "result", "is_error": False, "result": "ok", "session_id": "s-later"},
    ]
    body = "\n".join(f"echo '{json.dumps(e)}'" for e in events)
    monkeypatch.setenv("AI_FACT_CLAUDE", str(script(sandbox.bin / "claude-streams", body)))
    assert run("watch-prs") == 0
    assert runs_log(sandbox)[0]["session"] == "s-first"
    monkeypatch.setenv("AI_FACT_CLAUDE", str(script(sandbox.bin / "claude-quiet", 'echo \'{"type": "result"}\'')))
    assert run("watch-prs") == 0
    assert "session" not in runs_log(sandbox)[1], "a stream that names none"


@pytest.mark.usefixtures("terminal", "watcher")
def test_a_failed_claude_fails_the_run_and_logs_its_error(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")
    assert run("watch-prs") == 1
    # streamed as it came, then repeated above the end line (as on main)
    assert capsys.readouterr().out.endswith("error: session gone\nerror: session gone\n\n=== end: failed ===\n")
    assert runs_log(sandbox)[0]["status"] == "failed"
    [report] = (sandbox.data / "logs").glob("watch-prs-*.md")
    assert report.read_text() == "error: session gone\n"
    assert memory.recall("__system__")["results"] == [], "a failed run's error is not knowledge"


@pytest.mark.usefixtures("terminal", "watcher")
def test_an_error_result_fails_the_run(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    result = json.dumps({"type": "result", "is_error": True, "result": "rate limited"})
    monkeypatch.setenv("AI_FACT_CLAUDE", str(script(sandbox.bin / "claude-limited", f"echo '{result}'")))
    assert run("watch-prs") == 1
    assert runs_log(sandbox)[0]["status"] == "failed"
    assert next((sandbox.data / "logs").glob("watch-prs-*.md")).read_text() == "rate limited"


@pytest.mark.usefixtures("terminal", "watcher")
def test_a_claude_that_cannot_start_fails_the_run_with_its_error(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    locked_out = sandbox.bin / "claude-not-executable"
    locked_out.write_text("#!/bin/sh\n")  # no x bit
    monkeypatch.setenv("AI_FACT_CLAUDE", str(locked_out))
    assert run("watch-prs") == 1
    out = capsys.readouterr().out
    assert "Permission denied" in out, out
    assert out.endswith("=== end: failed ===\n")
    assert runs_log(sandbox)[0]["status"] == "failed"


@pytest.mark.usefixtures("terminal", "watcher")
def test_memory_that_fails_never_fails_a_run(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    def locked(*a: Any, **kw: Any) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(runner.memory, "recent_context", locked)
    monkeypatch.setattr(runner.memory, "remember", locked)
    assert run("watch-prs", "PROJ-1") == 0
    assert runs_log(sandbox)[0]["status"] == "done"
    [call] = sandbox.claude_calls()
    assert call["argv"][-1] == "Check PROJ-1, then PROJ-1 again.", "no memory: the prompt as written"


@pytest.mark.usefixtures("terminal", "watcher")
def test_a_missing_claude_fails_with_a_hint(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("AI_FACT_CLAUDE", str(sandbox.home / "no-claude"))
    assert run("watch-prs") == 1
    assert capsys.readouterr().out.endswith("claude CLI not found — install Claude Code\n=== end: failed ===\n")


@pytest.mark.usefixtures("terminal")
def test_a_stuck_run_is_killed_at_its_timeout(
    sandbox: Sandbox, watcher: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    sandbox.spec("watch-prs", watcher | {"timeout": 0.5})
    monkeypatch.setenv("FAKE_SLEEP", "30")  # the fake reads the sources, then hangs
    assert run("watch-prs") == 1
    assert next((sandbox.data / "logs").glob("watch-prs-*.md")).read_text() == "timed out"


@pytest.mark.usefixtures("terminal", "watcher")
def test_a_run_with_nothing_to_say_still_writes_a_report(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_FACT_CLAUDE", str(script(sandbox.bin / "claude-quiet", 'echo \'{"type": "result"}\'')))
    assert run("watch-prs") == 0
    assert next((sandbox.data / "logs").glob("watch-prs-*.md")).read_text() == "(no output)"
    assert memory.recall("pr-watcher", k=1)["results"][0]["text"] == "ran watch-prs (done)"


def test_a_run_by_hand_in_a_terminal_prints_there(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    runner.own_log("w", "PROJ-1")
    assert not (sandbox.data / "logs").exists()


def test_a_run_in_a_terminal_reads_as_going_in_its_log_until_it_ends(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Its output stays in the terminal, but its log gets its start and end lines: the server and a move read the
    ticket as running there (latest_run) and start no second run of it."""
    sandbox.spec("review", {"kind": "workflow", "steps": [{"who": "a2", "name": "rev", "do": "review"}]})
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    calls: list[tuple[str, ...]] = []

    def orchestrate(*argv: str) -> int:  # the run's work, under way
        calls.append(argv)
        assert runner.latest_run("review", "PROJ-8")[1] is True
        return 0

    monkeypatch.setattr(runner, "run_ai_fact", orchestrate)
    assert run("review", "PROJ-8") == 0
    assert calls == [("orchestrate", "review", "PROJ-8")]
    assert runner.latest_run("review", "PROJ-8")[1] is False
    out = capsys.readouterr().out
    marker = out.splitlines()[0]
    assert re.fullmatch(rf"=== run review PROJ-8 \S+ pid={os.getpid()} ===", marker), out
    assert out == f"{marker}\n=== end: done ===\n", "the terminal gets the output"
    log = (sandbox.data / "logs" / "review__PROJ-8.log").read_text()
    assert log == f"{marker}\n(run in a terminal: its output is there, not in this log)\n=== end: done ===\n"


def test_a_run_started_by_launchd_or_the_server_writes_everything_to_its_log(sandbox: Sandbox) -> None:
    code = "from ai_fact import runner; runner.own_log('w', 'PROJ-1'); print('out'); import sys; print('err', file=sys.stderr)"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert (r.stdout, r.stderr) == ("", "")
    assert (sandbox.data / "logs" / "w__PROJ-1.log").read_text() == "out\nerr\n"
