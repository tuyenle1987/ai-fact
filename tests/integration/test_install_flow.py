"""Install from the page, end to end: `ai-fact serve` writes the files the page generated into HOME and the
run-spec into the data dir, never loads launchctl, and `ai-fact run` then runs exactly what was installed."""

import json
import plistlib
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import Sandbox
from tests.integration.helpers import AI_FACT, ai_fact

SKILL = "---\nname: aifact-test-watch\ndescription: Check the open PRs\n---\nCheck the PRs of KEY.\n"
PERSONA = "---\nname: dev\n---\nYou are dev, a careful developer.\n"


def plist(slug: str) -> str:
    """What the page generates: launchd runs `ai-fact run <slug>` in a login shell."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict>\n'
        f"    <key>Label</key><string>com.local.{slug}</string>\n"
        "    <key>ProgramArguments</key>\n"
        f"    <array><string>/bin/zsh</string><string>-lc</string><string>ai-fact run {slug}</string></array>\n"
        "</dict></plist>"
    )


@dataclass
class Server:
    port: int

    def install(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """POST /api/install the way the page does: JSON from the page's own origin."""
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/install",
            data=json.dumps(body).encode(),
            headers={"Origin": f"http://localhost:{self.port}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())


@pytest.fixture
def server(sandbox: Sandbox, tmp_path: Path) -> Iterator[Server]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    log = tmp_path / "serve.log"
    with open(log, "w") as out:
        p = subprocess.Popen(
            [AI_FACT, "serve", "--port", str(port)], stdout=out, stderr=subprocess.STDOUT, env=sandbox.env()
        )
    try:
        for _ in range(150):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail(f"the server never answered: {log.read_text()}")
        yield Server(port)
    finally:
        p.send_signal(signal.SIGINT)  # ctrl-C: a clean stop, so coverage of the server process is saved
        try:
            p.wait(15)
        except subprocess.TimeoutExpired:
            p.kill()


@pytest.fixture
def installed(sandbox: Sandbox, server: Server) -> dict[str, dict[str, Any]]:
    """An agent, a watcher with its schedule, and a workflow that uses the agent, as Install sends them."""
    watcher_run = {
        "kind": "playbook",
        "skillPath": "~/.claude/skills/aifact-test-watch/SKILL.md",
        "prompt": "Check KEY.",
        "model": "sonnet",
        "tools": ["Bash(ai-fact connector github *)", "--dangerously-skip-permissions"],
        "agent": "pr-watcher",
    }
    step = {"who": "a1", "name": "dev", "do": "fix it", "agentFile": "~/.claude/agents/dev.md", "model": "sonnet"}
    bodies = {
        "dev": {"slug": "dev", "files": [{"path": "~/.claude/agents/dev.md", "content": PERSONA}]},
        "aifact-test-watch": {
            "slug": "aifact-test-watch",
            "files": [
                {"path": "~/.claude/skills/aifact-test-watch/SKILL.md", "content": SKILL},
                {
                    "path": "~/Library/LaunchAgents/com.local.aifact-test-watch.plist",
                    "content": plist("aifact-test-watch"),
                },
            ],
            "run": watcher_run,
        },
        "fix-bugs": {"slug": "fix-bugs", "files": [], "run": {"kind": "workflow", "steps": [step]}},
    }
    out = {}
    for slug, body in bodies.items():
        code, res = server.install(body)
        assert (code, res["ok"]) == (200, True), res
        out[slug] = res
    return out


def test_install_writes_each_file_into_home_and_the_run_spec_into_the_data_dir(
    sandbox: Sandbox, installed: dict[str, dict[str, Any]]
) -> None:
    home = sandbox.home
    agent, skill = (
        home / ".claude" / "agents" / "dev.md",
        home / ".claude" / "skills" / "aifact-test-watch" / "SKILL.md",
    )
    job = home / "Library" / "LaunchAgents" / "com.local.aifact-test-watch.plist"
    assert (agent.read_text(), skill.read_text()) == (PERSONA, SKILL)
    assert installed["dev"] == {"ok": True, "slug": "dev", "written": [str(agent.resolve())]}
    assert installed["aifact-test-watch"]["written"] == [str(skill.resolve()), str(job.resolve())]
    spec = json.loads((sandbox.data / "runs" / "aifact-test-watch.json").read_text())
    assert spec["tools"] == ["Bash(ai-fact connector github *)"], "a tool that is a flag is dropped"
    assert json.loads((sandbox.data / "runs" / "fix-bugs.json").read_text())["steps"][0]["name"] == "dev"


def test_the_schedule_is_written_pinned_to_this_ai_fact_and_never_loaded(
    sandbox: Sandbox, installed: dict[str, dict[str, Any]]
) -> None:
    job = sandbox.home / "Library" / "LaunchAgents" / "com.local.aifact-test-watch.plist"
    pinned = f"AI_FACT_HOME={sandbox.data} {AI_FACT} run aifact-test-watch"
    assert f"<string>{pinned}</string>" in job.read_text(), "launchd has neither ai-fact on PATH nor AI_FACT_HOME"
    assert (
        installed["aifact-test-watch"]["schedule"] == f"written, not loaded — to enable: launchctl load {job.resolve()}"
    )
    assert "schedule" not in installed["dev"]
    assert not sandbox.launchctl_log.exists(), "install ran launchctl"


def test_the_schedule_runs_as_launchd_would_with_no_ai_fact_settings(
    sandbox: Sandbox, installed: dict[str, dict[str, Any]]
) -> None:
    job = sandbox.home / "Library" / "LaunchAgents" / "com.local.aifact-test-watch.plist"
    shell, flag, line = plistlib.loads(job.read_bytes())["ProgramArguments"]
    assert (shell, flag) == ("/bin/zsh", "-lc")
    env = {k: v for k, v in sandbox.env().items() if k != "AI_FACT_HOME"}  # launchd's: only what the plist sets
    r = subprocess.run(["/bin/sh", "-c", line], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr  # without the pin: "no run-spec", and the job did nothing
    assert len(sandbox.claude_calls()) == 1


def test_what_was_installed_runs(sandbox: Sandbox, installed: dict[str, dict[str, Any]]) -> None:
    r = ai_fact("run", "aifact-test-watch", "PROJ-3")
    assert r.returncode == 0, (sandbox.data / "logs" / "aifact-test-watch__PROJ-3.log").read_text()
    [watch] = sandbox.claude_calls()
    assert watch["argv"][-1].endswith("Check PROJ-3.")
    assert SKILL in watch["argv"]
    r = ai_fact("run", "fix-bugs", "PROJ-4")
    assert r.returncode == 0, (sandbox.data / "logs" / "fix-bugs__PROJ-4.log").read_text()
    dev = [c["argv"] for c in sandbox.claude_calls() if c["argv"] != ["--version"]][1]
    assert dev[dev.index("--append-system-prompt") + 1] == PERSONA, "the installed agent is the step's persona"
    assert not sandbox.launchctl_log.exists()
