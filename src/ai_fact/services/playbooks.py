"""The Playbooks screen: what discovery and pruning made, whether they are scheduled, and a person's clicks."""

import subprocess
from typing import Any

from ai_fact import paths, playbooks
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
    """install / discard a draft, add / drop a term, apply / dismiss a proposal."""
    return playbooks.act(action, ident)
