"""The names the page sends, cut down to what is safe in a file path or an argv."""

import re


def clean_slug(s: str | None) -> str:
    """Lowercase letters, digits and dashes: no '/', '.' or glob character reaches a path."""
    s = re.sub(r"[^a-z0-9-]", "", (s or "").lower())
    return s or "item"


def clean_key(key: str | None) -> str:
    """A ticket key: letters, digits and dashes only, so no space, '/' or '.' reaches the run's argv or log name."""
    return re.sub(r"[^A-Za-z0-9-]", "", key or "")
