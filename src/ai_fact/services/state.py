"""The page's saved state: config.json in the data dir, else the starter examples. Stored exactly as sent."""

import json
from typing import Any

from ai_fact import paths

DEFAULT_SCRIPTS = "ai-fact connector"


def load() -> Any:
    for f in (paths.config_file(), paths.seed_file()):
        if f.exists():
            try:
                return json.loads(f.read_text())
            except Exception:
                pass
    return {"playbooks": [], "agents": [], "workflows": [], "tasks": [], "scripts": DEFAULT_SCRIPTS}


def save(doc: Any) -> None:
    cfg = paths.config_file()
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps(doc, indent=2))
