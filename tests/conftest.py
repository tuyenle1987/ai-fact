"""Every test runs in a sandbox: a tmp HOME, a tmp AI_FACT_HOME, and the fake claude on AI_FACT_CLAUDE.

A guard fails any test that changes the real HOME's ~/.claude/skills, ~/.claude/agents or
~/Library/LaunchAgents. launchctl and the browser are fakes on PATH, so no test reaches the real ones.
"""

import json
import os
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from ai_fact import memory

REAL_HOME = Path(os.path.expanduser("~"))  # read at import, before any test points HOME elsewhere
GUARDED = (REAL_HOME / ".claude" / "skills", REAL_HOME / ".claude" / "agents", REAL_HOME / "Library" / "LaunchAgents")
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


@pytest.fixture(autouse=True)
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Sandbox:
    home, data, bin_dir = tmp_path / "home", tmp_path / "ai-fact-home", tmp_path / "bin"
    home.mkdir()
    bin_dir.mkdir()
    box = Sandbox(
        home=home,
        data=data,
        bin=bin_dir,
        claude=script(bin_dir / "claude", f'exec "{sys.executable}" "{FAKE_CLAUDE}" "$@"'),
        claude_log=tmp_path / "claude-calls.jsonl",
        launchctl_log=tmp_path / "launchctl-calls.log",
        browser_log=tmp_path / "browser-calls.log",
    )
    script(bin_dir / "launchctl", f'echo "$@" >> "{box.launchctl_log}"\nexit 1')  # nothing is ever loaded
    script(bin_dir / "browser", f'echo "$@" >> "{box.browser_log}"')
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AI_FACT_HOME", str(data))
    monkeypatch.setenv("AI_FACT_CLAUDE", str(box.claude))
    for name in ("AI_FACT_DB", "AI_FACT_MODEL", "AI_FACT_CONTEXT", "FAKE_CLAUDE_MODE", "FAKE_CLAUDE_STATE", "PORT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FAKE_SLEEP", "0")
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(box.claude_log))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("BROWSER", str(bin_dir / "browser"))
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")  # an installed embedder must not download a model
    monkeypatch.setattr(memory, "_embedder", None)  # recency/keyword recall unless a test injects one
    monkeypatch.setattr(memory, "_resolved", True)
    return box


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
