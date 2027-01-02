"""The Playbooks screen: what discovery and pruning made, whether they are scheduled, a person's clicks, and the
library of every playbook."""

import contextlib
import subprocess
from typing import Any

from ai_fact import library, paths, playbooks
from ai_fact.services.names import clean_slug
from ai_fact.services.runs import pipeline_running


def schedules() -> dict[str, str]:
    """Is discovery / pruning on its schedule? The launchd file can exist without being loaded."""
    out = {}
    for job in ("playbook-miner", "playbook-pruner"):
        f = paths.launch_agents_dir() / f"com.local.{job}.plist"
        loaded = (
            f.exists()
            and subprocess.run(["launchctl", "list", f"com.local.{job}"], capture_output=True).returncode == 0
        )
        out[job] = "on" if loaded else ("written" if f.exists() else "off")
    return out


def overview() -> dict[str, Any]:
    return dict(playbooks.summary(), schedule=schedules(), skills=playbooks.list_skills(), running=pipeline_running())


def view(slug: str) -> dict[str, Any]:
    return playbooks.view(clean_slug(slug))


def act(action: str, ident: str) -> dict[str, Any]:
    """install / discard a draft, add / drop a term, apply / dismiss a proposal, apply / dismiss / remove a rule."""
    done = playbooks.act(action, ident)
    with contextlib.suppress(Exception):  # the library is a cache: its failure never fails the click
        library.refresh(force=True)  # what the click wrote or archived is in the library at once
    return done


def search_library(q: str = "", n: str = "50") -> dict[str, Any]:
    """The library's best n matches for q (n from 1 to 200), and how many playbooks it holds."""
    items = library.search(q, max(1, min(200, int(n))))
    return {"total": library.total(), "items": items}


def read_library(slug: str) -> dict[str, Any]:
    """One playbook's SKILL.md, by the slug the library lists. Raises library.NotFound."""
    return {"slug": slug, "text": library.read(slug)}
