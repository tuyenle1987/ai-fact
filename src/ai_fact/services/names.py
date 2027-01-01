"""The names the page sends, cut down to what is safe in a file path or an argv."""

import re

from ai_fact import paths


def clean_slug(s: str | None) -> str:
    """Lowercase letters, digits and dashes: no '/', '.' or glob character reaches a path."""
    s = re.sub(r"[^a-z0-9-]", "", (s or "").lower())
    return s or "item"


def clean_key(key: str | None) -> str:
    """A ticket key: letters, digits and dashes only, so no space, '/' or '.' reaches the run's argv or log name.
    One with no letter or digit is no ticket, as the board and the orchestrator read it (paths.clean_key)."""
    return paths.clean_key(key or "")
