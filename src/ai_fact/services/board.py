"""A task's board as the page shows it, with the task's numbers so far, and a person's post from the page."""

import datetime
from typing import Any

from ai_fact import board, paths, taskstats
from ai_fact.services.names import clean_key, clean_slug


def read_board(slug: str, key: str) -> dict[str, Any]:
    """The task's posts, oldest first, its numbers measured up to now, and the factory's typical numbers."""
    slug, key = clean_slug(slug), clean_key(key)
    now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    return {
        "slug": slug,
        "key": key,
        "posts": board.read(slug, key),
        "numbers": taskstats.measure(slug, key, until=now),
        "typical": taskstats.typical(slug),
    }


def post_board(slug: str | None, key: str | None, text: Any) -> dict[str, Any]:
    """A person's post, only to an installed factory's board (as starting a run asks). One over the page's cap is
    refused, so the person can shorten it: the board itself keeps any post whole."""
    slug = clean_slug(slug)
    if not paths.run_spec(slug).exists():
        raise ValueError(f"{slug} is not installed")
    text = text if isinstance(text, str) else ""  # a number or a list is nothing to post, never stored as its repr
    if len(text) > board.POST_MAX:
        raise ValueError(f"a post is at most {board.POST_MAX} characters")
    return {"ok": True, "post": board.post(slug, clean_key(key), "person", text, kind="person")}
