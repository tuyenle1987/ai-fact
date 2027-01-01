"""POST /api/install: write the files the page generated into the tmp HOME, only into the slug's own places
(its skill folder, its agent file, its launchd plist), and its run-spec. It never loads launchd."""

import json
import shlex
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import pytest
from fastapi.testclient import TestClient

from ai_fact import paths, playbooks
from tests.conftest import HAND_MADE, Sandbox
from tests.integration.api_client import page_client

SLUG = "aifact-test-watch"  # no real launchd job is named this, should a test ever reach the real HOME
SKILL = f"~/.claude/skills/{SLUG}/SKILL.md"
PLIST = f"""<plist version="1.0"><dict>
    <key>Label</key><string>com.local.{SLUG}</string>
    <key>ProgramArguments</key>
    <array>
      <string>/bin/zsh</string><string>-lc</string>
      <string>ai-fact run {SLUG}</string>
    </array>
</dict></plist>"""


@pytest.fixture
def api() -> Iterator[TestClient]:
    with page_client() as client:
        yield client


def install(api: TestClient, files: list[tuple[str, str]], run: dict[str, Any] | None = None, slug: str = SLUG) -> Any:
    body = {"kind": "playbook", "slug": slug, "files": [{"path": p, "content": c} for p, c in files], "run": run}
    return api.post("/api/install", json=body)


def written(sandbox: Sandbox) -> list[str]:
    """Every file under the tmp HOME and the data dir."""
    return sorted(str(p) for root in (sandbox.home, sandbox.data) for p in root.rglob("*") if p.is_file())


def test_install_writes_the_skill_agent_and_plist_and_the_run_spec(api: TestClient, sandbox: Sandbox) -> None:
    files = [
        (SKILL, f"---\nname: {SLUG}\n---\nCheck the PRs.\n"),
        (f"~/.claude/skills/{SLUG}/scripts/check.sh", "echo checking\n"),
        (f"~/.claude/agents/{SLUG}.md", "You watch PRs."),
        (f"~/Library/LaunchAgents/com.local.{SLUG}.plist", PLIST),
    ]
    run = {"kind": "playbook", "model": "sonnet", "tools": ["Bash(gh *)", "--dangerously-skip-permissions", 7]}
    r = install(api, files, run)

    targets = [Path(p.replace("~", str(sandbox.home), 1)).resolve() for p, _ in files]
    plist = targets[-1]
    assert r.json() == {
        "ok": True,
        "slug": SLUG,
        "written": [str(t) for t in targets],
        "schedule": f"written, not loaded — to enable: launchctl load {plist}",
    }
    for (_, content), target in zip(files[:-1], targets[:-1], strict=True):
        assert target.read_text() == content
    # launchd's PATH may not hold ai-fact, nor its environment this data dir: the plist names both
    pinned = xml_escape(f"AI_FACT_HOME={sandbox.data} {shlex.join(paths.ai_fact_command())}")
    assert plist.read_text() == PLIST.replace("<string>ai-fact ", f"<string>{pinned} ")
    assert Path(paths.ai_fact_command()[0]).is_absolute()
    # a flag in the tools would reach claude's argv: dropped, as is a tool that isn't text
    assert json.loads(paths.run_spec(SLUG).read_text()) == {
        "kind": "playbook",
        "model": "sonnet",
        "tools": ["Bash(gh *)"],
    }
    assert list(paths.runs_dir().glob(".*.tmp")) == []  # written whole, then moved into place
    assert not sandbox.launchctl_log.exists()  # never loaded


def test_an_odd_install_path_or_data_dir_cannot_break_the_plist(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(paths, "ai_fact_command", lambda: ["/opt/my apps/a&b<c>/ai-fact"])
    monkeypatch.setenv("AI_FACT_HOME", "/data/my d'ata")
    install(api, [(f"~/Library/LaunchAgents/com.local.{SLUG}.plist", PLIST)])
    plist = sandbox.home / "Library" / "LaunchAgents" / f"com.local.{SLUG}.plist"
    cmd = "AI_FACT_HOME='/data/my d'\"'\"'ata' '/opt/my apps/a&amp;b&lt;c&gt;/ai-fact' run aifact-test-watch"
    assert f"<string>{cmd}</string>" in plist.read_text()


def test_with_no_data_dir_set_the_plist_only_pins_ai_fact(
    api: TestClient, sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AI_FACT_HOME")  # the default ~/.ai-fact: launchd's login shell has the same HOME
    install(api, [(f"~/Library/LaunchAgents/com.local.{SLUG}.plist", PLIST)])
    plist = sandbox.home / "Library" / "LaunchAgents" / f"com.local.{SLUG}.plist"
    assert f"<string>{xml_escape(shlex.join(paths.ai_fact_command()))} run {SLUG}</string>" in plist.read_text()


def test_the_old_pages_run_sh_schedule_runs_this_ai_fact_not_the_old_app(api: TestClient, sandbox: Sandbox) -> None:
    old = PLIST.replace(f"<string>ai-fact run {SLUG}</string>", f"<string>~/ai-fact/run.sh {SLUG} PROJ-1</string>")
    install(api, [(f"~/Library/LaunchAgents/com.local.{SLUG}.plist", old)])
    plist = sandbox.home / "Library" / "LaunchAgents" / f"com.local.{SLUG}.plist"
    pinned = xml_escape(f"AI_FACT_HOME={sandbox.data} {shlex.join(paths.ai_fact_command())}")
    assert plist.read_text() == PLIST.replace(
        f"<string>ai-fact run {SLUG}</string>", f"<string>{pinned} run {SLUG} PROJ-1</string>"
    )


def test_a_run_spec_gets_the_default_model_and_no_tools(api: TestClient) -> None:
    r = install(api, [], {"kind": "pipeline", "job": "discover"}, slug="playbook-miner")
    assert r.json() == {"ok": True, "slug": "playbook-miner", "written": []}
    spec = json.loads(paths.run_spec("playbook-miner").read_text())
    assert spec == {"kind": "pipeline", "job": "discover", "tools": [], "model": "opus"}
    install(api, [], {"kind": "pipeline", "model": 5}, slug="playbook-pruner")
    assert json.loads(paths.run_spec("playbook-pruner").read_text())["model"] == "5"


@pytest.mark.parametrize(
    ("slug", "cleaned"),
    [("PR Watch!", "prwatch"), ("../../evil", "evil"), ("", "item"), (None, "item")],
)
def test_the_slug_is_cut_down_to_letters_digits_and_dashes(api: TestClient, slug: str | None, cleaned: str) -> None:
    r = api.post("/api/install", json={"slug": slug, "files": [], "run": {"kind": "playbook"}})
    assert r.json() == {"ok": True, "slug": cleaned, "written": []}
    assert paths.run_spec(cleaned).is_file()


@pytest.mark.parametrize(
    "path",
    [
        "~/notes.md",
        "/etc/paths",
        "~/.zshrc",
        "~/.claude/settings.json",
        f"~/.claude/skills/{SLUG}/../other/SKILL.md",  # ../ out of the slug's folder
        "~/.claude/skills/other/SKILL.md",  # another skill
        f"~/.claude/skills/{SLUG}-2/SKILL.md",  # a name that starts with the slug
        "~/.claude/agents/other.md",
        f"~/.claude/agents/{SLUG}.md.bak",
        "~/Library/LaunchAgents/com.local.other.plist",
        f"~/Library/LaunchAgents/com.other.{SLUG}.plist",
    ],
)
def test_a_path_outside_the_slugs_own_files_is_a_400_and_nothing_is_written(
    api: TestClient, sandbox: Sandbox, path: str
) -> None:
    before = written(sandbox)
    r = install(api, [(SKILL, "fine"), (path, "pwned")], {"kind": "playbook"})
    assert (r.status_code, r.json()) == (400, {"error": f"path not allowed for '{SLUG}': {path}"})
    assert written(sandbox) == before  # not even the allowed file listed first, nor the run-spec


def test_a_link_in_the_skill_folder_cannot_lead_out_of_it(api: TestClient, sandbox: Sandbox) -> None:
    outside = sandbox.home / "elsewhere"
    outside.mkdir()
    folder = sandbox.home / ".claude" / "skills" / SLUG
    folder.mkdir(parents=True)
    (folder / "link").symlink_to(outside)
    path = f"~/.claude/skills/{SLUG}/link/SKILL.md"
    r = install(api, [(path, "pwned")])
    assert (r.status_code, r.json()) == (400, {"error": f"path not allowed for '{SLUG}': {path}"})
    assert list(outside.iterdir()) == []


def test_a_skill_someone_made_by_hand_is_never_overwritten(api: TestClient, hand_made: Path) -> None:
    r = install(api, [("~/.claude/skills/hand-made/SKILL.md", "mine now")], {"kind": "playbook"}, slug="hand-made")
    error = "~/.claude/skills/hand-made/ is a skill made outside this app. Pick another name so it isn't overwritten."
    assert r.json() == {"ok": False, "error": error}
    assert hand_made.read_text() == HAND_MADE
    assert not paths.run_spec("hand-made").exists()
    # its name is still free for an agent file: only the skill folder is someone else's
    assert install(api, [("~/.claude/agents/hand-made.md", "an agent")], slug="hand-made").json()["ok"] is True


def test_a_skill_this_app_made_is_overwritten_on_reinstall(api: TestClient, sandbox: Sandbox) -> None:
    skill = sandbox.home / ".claude" / "skills" / SLUG / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text(f"old\n{playbooks.MARK}\n")
    assert install(api, [(SKILL, "new")]).json()["ok"] is True
    assert skill.read_text() == "new"
