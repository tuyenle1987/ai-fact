"""Install: write the Claude Code files the page generated, only into the slug's own places, plus its run-spec.

Never runs launchctl: loading a launchd job is left to the user, who gets the command.
Nothing here trusts file content enough to execute it.
"""

import contextlib
import json
import os
import shlex
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from ai_fact import claude, library, paths, playbooks
from ai_fact.services.names import clean_slug


def safe_install_path(path_str: str, slug: str) -> Path:
    """Resolve an install path and refuse anything outside THIS slug's own files:
    ~/.claude/skills/<slug>/**, ~/.claude/agents/<slug>.md, or its launchd plist.
    Scoping to the slug stops one install from overwriting another skill/agent, and
    the resolve() blocks ../ traversal."""
    p = Path(os.path.expanduser(path_str)).resolve()
    skill_dir = (paths.skills_dir() / slug).resolve()
    try:
        p.relative_to(skill_dir)
        return p
    except ValueError:
        pass
    if p == (paths.agents_dir() / f"{slug}.md").resolve():
        return p
    if p == (paths.launch_agents_dir() / f"com.local.{slug}.plist").resolve():
        return p
    raise ValueError(f"path not allowed for '{slug}': {path_str}")


def sanitize_run(run: dict[str, Any] | None) -> dict[str, Any]:
    """The run-spec is replayed into a `claude` argv by the runner, so strip anything
    that could inject a CLI flag or widen permissions."""
    r = dict(run or {})
    r["tools"] = claude.safe_tools(r.get("tools") or [])
    r["model"] = str(r.get("model", "opus"))
    return r


def pin_plist(content: str) -> str:
    """The page's plist runs `ai-fact run <slug>` in launchd's login shell, which may have neither ai-fact on
    PATH nor this server's AI_FACT_HOME: pin both, or the run finds no run-spec. The old page's
    `~/ai-fact/run.sh <slug>` is pinned the same way, so it never schedules the old app."""
    cmd = shlex.join(paths.ai_fact_command())
    if os.environ.get(paths.HOME_ENV):
        cmd = f"{paths.HOME_ENV}={shlex.quote(str(paths.data_dir()))} {cmd}"
    pinned = f"<string>{xml_escape(cmd)} "
    return content.replace("<string>ai-fact ", pinned).replace("<string>~/ai-fact/run.sh ", f"{pinned}run ")


def install(slug: Any, files: Iterable[Any], run: Any) -> dict[str, Any]:
    """Write ONLY this slug's own files ({path, content} each) and its run-spec. Every path is checked before
    anything is written, so one refused path writes nothing. Values are used as the page sent them, as before:
    a wrong type fails where the old handler failed (a 500), and a content of null is refused before it is written."""
    slug = clean_slug(slug)
    written = []
    schedule = None
    targets = [(safe_install_path(f["path"], slug), f.get("content", "")) for f in files]
    skill_dir = (paths.skills_dir() / slug).resolve()
    a_skill = any(skill_dir in p.parents for p, _ in targets)
    if a_skill and not playbooks.skill_owned(slug):
        return {
            "ok": False,
            "error": f"~/.claude/skills/{slug}/ is a skill made outside this app. "
            "Pick another name so it isn't overwritten.",
        }
    for p, content in targets:
        if p.name.endswith(".plist"):
            content = pin_plist(content)
            schedule = p
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        written.append(str(p))
    if a_skill:
        with contextlib.suppress(Exception):  # the library is a cache: its failure never fails the install
            library.refresh(force=True)  # the playbook is in the library at once
    if run:
        runs = paths.runs_dir()
        runs.mkdir(parents=True, exist_ok=True)
        tmp = runs / f".{slug}.{threading.get_ident()}.tmp"
        tmp.write_text(json.dumps(sanitize_run(run), indent=2))
        os.replace(tmp, paths.run_spec(slug))  # a run starting now reads the old spec or the new one, never half
    out: dict[str, Any] = {"ok": True, "slug": slug, "written": written}
    if schedule:
        out["schedule"] = f"written, not loaded — to enable: launchctl load {schedule}"
    return out
