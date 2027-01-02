"""Every test runs in a sandbox: a tmp HOME, a tmp AI_FACT_HOME, and the fake claude on AI_FACT_CLAUDE.

Guards fail a test that changes the real HOME's ~/.claude/skills, ~/.claude/agents, ~/.claude/CLAUDE.md or
~/Library/LaunchAgents, or that would start a claude outside its own folder. launchctl, curl and the browser are
fakes on PATH, and a claude and a curl that refuse to run come right after them, so a shell that misses a fake
stops there.
"""

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from ai_fact import claude, memory

REAL_HOME = Path(os.path.expanduser("~"))  # read at import, before any test points HOME elsewhere
GUARDED = (
    REAL_HOME / ".claude" / "skills",
    REAL_HOME / ".claude" / "agents",
    REAL_HOME / "Library" / "LaunchAgents",
    REAL_HOME / ".claude" / "CLAUDE.md",  # a file: snapshot sees its mtime
)
# Claude Code syncs claude.ai skills into skills/synced/ by itself, mid-run; no test installs a slug named synced
UNGUARDED = {GUARDED[0] / "synced"}
FAKE_CLAUDE = Path(__file__).resolve().parent / "fakes" / "fake_claude.py"


def snapshot(depth: int | None = None) -> dict[str, tuple[int, int]]:
    """mtime and size of every entry under the guarded folders, down to `depth` levels."""
    out: dict[str, tuple[int, int]] = {}
    for root in GUARDED:
        if not root.exists():
            out[str(root)] = (-1, -1)
            continue
        out[str(root)] = (root.stat().st_mtime_ns, 0)
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if Path(dirpath, d) not in UNGUARDED]
            for name in dirnames + filenames:
                try:
                    st = os.lstat(os.path.join(dirpath, name))
                except OSError:
                    continue
                out[os.path.join(dirpath, name)] = (st.st_mtime_ns, st.st_size)
            if depth is not None and len(Path(dirpath).relative_to(root).parts) + 1 >= depth:
                dirnames.clear()
    return out


def changed(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> list[str]:
    return sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))


@pytest.fixture(scope="session", autouse=True)
def real_home_untouched() -> Iterator[None]:
    before = snapshot()
    yield
    diff = changed(before, snapshot())
    if diff:
        pytest.fail(f"the test run changed the real HOME: {diff[:20]}")


@pytest.fixture(autouse=True)
def real_home_untouched_by_this_test() -> Iterator[None]:
    before = snapshot(depth=2)
    yield
    diff = changed(before, snapshot(depth=2))
    if diff:
        pytest.fail(f"this test changed the real HOME: {diff[:20]}")


@dataclass
class Sandbox:
    home: Path  # $HOME
    data: Path  # $AI_FACT_HOME
    bin: Path  # first on PATH: claude, launchctl, browser fakes
    claude: Path  # $AI_FACT_CLAUDE
    claude_log: Path
    launchctl_log: Path
    browser_log: Path
    curl_log: Path
    refused_log: Path  # one line per run of the refusing claude or curl on PATH
    started: list[dict[str, Any]] = field(default_factory=list)  # each process this test started, and how
    refused: list[str] = field(default_factory=list)  # each claude outside the test's folder it tried to start

    def claude_calls(self) -> list[dict[str, Any]]:
        """Every call the fake claude got, oldest first."""
        if not self.claude_log.exists():
            return []
        return [json.loads(ln) for ln in self.claude_log.read_text().splitlines()]

    def env(self, **extra: str) -> dict[str, str]:
        """This sandbox's environment, for a subprocess."""
        return {**os.environ, **extra}

    def spec(self, slug: str, body: dict[str, Any]) -> Path:
        """Write runs/<slug>.json, the run-spec Install writes."""
        f = self.data / "runs" / f"{slug}.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(body))
        return f


def script(path: Path, body: str) -> Path:
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return path


WATCHED = ("stdin", "stdout", "stderr", "cwd", "env", "start_new_session")  # how Sandbox.started records a start


def only_claudes_inside(box: Sandbox, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A claude that Python starts from outside this test's folder (the real one, on PATH or where its installer
    puts it) fails the test before it runs. This sees only Python's own starts: a claude a shell looks up on PATH
    meets the refusing one in the sandbox first."""
    inside = os.path.realpath(root) + os.sep

    class Guarded(subprocess.Popen):  # type: ignore[type-arg]
        def __new__(cls, args: Any, *rest: Any, **kw: Any) -> "Guarded":  # before __init__: no half-made Popen
            argv = [args] if isinstance(args, str | bytes | os.PathLike) else list(args)
            exe = os.fsdecode(kw.get("executable") or argv[0])
            path = (kw.get("env") or os.environ).get("PATH")
            found = exe if os.sep in exe else shutil.which(exe, path=path)
            claude = found and Path(found).name == "claude" and os.path.exists(found)
            if claude and not os.path.realpath(found).startswith(inside):
                box.refused.append(found)
                pytest.fail(f"this test would run a claude outside its folder: {found}")
            box.started.append({"argv": [os.fsdecode(a) for a in argv], **{k: kw.get(k) for k in WATCHED}})
            return super().__new__(cls)

    monkeypatch.setattr(subprocess, "Popen", Guarded)


@pytest.fixture(autouse=True)
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Sandbox]:
    home, data, bin_dir, refuse = tmp_path / "home", tmp_path / "ai-fact-home", tmp_path / "bin", tmp_path / "refuse"
    home.mkdir()
    bin_dir.mkdir()
    refuse.mkdir()
    refused_log = tmp_path / "refused.log"
    for name in ("claude", "curl"):  # next on PATH after the fakes, before the real PATH's own
        script(refuse / name, f'echo "$0" >> "{refused_log}"\nexit 127')
    box = Sandbox(
        home=home,
        data=data,
        bin=bin_dir,
        claude=script(bin_dir / "claude", f'exec "{sys.executable}" "{FAKE_CLAUDE}" "$@"'),
        claude_log=tmp_path / "claude-calls.jsonl",
        launchctl_log=tmp_path / "launchctl-calls.log",
        browser_log=tmp_path / "browser-calls.log",
        curl_log=tmp_path / "curl-calls.log",
        refused_log=refused_log,
    )
    script(bin_dir / "launchctl", f'echo "$@" >> "{box.launchctl_log}"\nexit 1')  # nothing is ever loaded
    script(bin_dir / "browser", f'echo "$@" >> "{box.browser_log}"')
    script(bin_dir / "curl", f'echo "$@" >> "{box.curl_log}"\nexit 7')  # nothing is ever downloaded
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AI_FACT_HOME", str(data))
    monkeypatch.setenv("AI_FACT_CLAUDE", str(box.claude))
    fakes = ("MODE", "STATE", "VERSION", "AUTH", "AUTH_EXIT", "AUTH_SLEEP", "LOGIN", "OPTIONS")
    for name in (
        *("AI_FACT_DB", "AI_FACT_MODEL", "AI_FACT_CONTEXT", *[f"FAKE_CLAUDE_{f}" for f in fakes], "PORT"),
        *("FAKE_DECISION", "FAKE_DECIDER_SLEEP", "FAKE_DECIDER_BARRIER", "FAKE_SUMMARY", "FAKE_SUMMARY_SLEEP"),
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FAKE_SLEEP", "0")
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(box.claude_log))
    monkeypatch.setenv("PATH", os.pathsep.join([str(bin_dir), str(refuse), os.environ.get("PATH", "")]))
    monkeypatch.setenv("BROWSER", str(bin_dir / "browser"))
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")  # an installed embedder must not download a model
    monkeypatch.setattr(memory, "_embedder", None)  # recency/keyword recall unless a test injects one
    monkeypatch.setattr(memory, "_resolved", True)
    claude._agent_version.cache_clear()  # asked once per process: each test's fake claude answers its own
    only_claudes_inside(box, tmp_path, monkeypatch)
    yield box
    # a refusal the code under test caught and went on from fails the test here
    hit = box.refused + (refused_log.read_text().split() if refused_log.exists() else [])
    assert not hit, f"this test tried to run a claude or curl outside its folder: {hit}"


@pytest.fixture
def tokyo() -> Iterator[None]:
    """This machine's local time zone is Asia/Tokyo for the test: UTC+9 all year, so local midnight is 15:00 UTC."""
    old = os.environ.get("TZ")
    os.environ["TZ"] = "Asia/Tokyo"
    time.tzset()
    yield
    if old is None:
        del os.environ["TZ"]
    else:
        os.environ["TZ"] = old
    time.tzset()


HAND_MADE = "---\nname: hand-made\ndescription: mine\n---\nby hand\n"


@pytest.fixture
def hand_made(sandbox: Sandbox) -> Path:
    """~/.claude/skills/hand-made/SKILL.md, a skill someone wrote by hand: this app must never overwrite it."""
    f = sandbox.home / ".claude" / "skills" / "hand-made" / "SKILL.md"
    f.parent.mkdir(parents=True)
    f.write_text(HAND_MADE)
    return f


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        parts = item.path.parts
        if "unit" in parts:
            item.add_marker(pytest.mark.unit)
        elif "integration" in parts:
            item.add_marker(pytest.mark.integration)
