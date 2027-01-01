"""A task's board: one per task (one factory, one ticket), where agents and the person post for the steps after them.

  ai-fact board post <slug> <KEY or -> <step> <text...>   post as that step of the run spec
  ai-fact board show <slug> <KEY or ->

The board is logs/<slug>__<KEY>.board.jsonl, or logs/<slug>.board.jsonl with no ticket, kept forever like
the run log. Each line is one post: at, who, step, kind (step for a step's reply, post for an agent's own
post, person, meeting, decision for what happens at the task's end, handoff for a task moved here) and text.
A post copied from another factory's board also holds from: the factory it was written in.
"""

import datetime
import fcntl
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from typing import Any, NoReturn

from ai_fact import paths

POST_MAX = 4000  # a step's reply keeps its end, where its summary is; every other post keeps its start
# render() shows at most this many bytes of UTF-8, names, indents and its cut note included: a prompt goes to claude
# as one argument, which Linux caps at 128 KiB, and 60,000 characters of CJK text are 180,000 bytes
PROMPT_MAX = 60000
USAGE = "usage: ai-fact board post <slug> <KEY or -> <step> <text...>  |  ai-fact board show <slug> <KEY or ->"
# An argument ends at a NUL, and UTF-8 has no lone surrogate (what a non-UTF-8 byte in an argument becomes): a post
# holding either would break every prompt, pipe and page that carries the board after it.
UNSENDABLE = re.compile(r"[\x00\ud800-\udfff]")


def clean(text: str) -> str:
    """text with each NUL and lone surrogate replaced by U+FFFD, so any prompt, pipe or page can carry it."""
    return UNSENDABLE.sub("\ufffd", text)


def _cleaned(x: Any) -> Any:
    """A JSON value with every string in it cleaned: a hand-edited line may hold one anywhere."""
    if isinstance(x, str):
        return clean(x)
    if isinstance(x, list):
        return [_cleaned(v) for v in x]
    if isinstance(x, dict):
        return {clean(k): _cleaned(v) for k, v in x.items()}
    return x


def entry(
    who: str, text: str, *, step: int | None = None, kind: str = "post", came_from: str | None = None
) -> dict[str, Any]:
    """One post as the board keeps it: cut to POST_MAX and cleaned, timed now. came_from, for a post copied from
    another factory's board: the factory it was written in."""
    rec = {
        "at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "who": who,
        "step": step,
        "kind": kind,
        "text": text[-POST_MAX:] if kind == "step" else text[:POST_MAX],
    }
    if came_from:
        rec["from"] = came_from
    cleaned: dict[str, Any] = _cleaned(rec)
    return cleaned


def post(
    slug: str,
    key: str,
    who: str,
    text: str,
    *,
    step: int | None = None,
    kind: str = "post",
    came_from: str | None = None,
) -> dict[str, Any]:
    """Add one post (its entry()) to the task's board and return it."""
    if not text.strip():
        raise ValueError("nothing to post")
    rec = entry(who, text, step=step, kind=kind, came_from=came_from)
    f = paths.board_file(slug, key)
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "ab+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)  # a person and an agent posting at once: each line lands whole
        if fh.seek(0, os.SEEK_END):
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":  # a torn last line must not swallow this post
                fh.write(b"\n")
        fh.write((json.dumps(rec) + "\n").encode())
    return rec


def read(slug: str, key: str = "") -> list[dict[str, Any]]:
    """The task's posts, oldest first, cleaned. A torn or foreign line is skipped, so one bad line never hides the
    rest."""
    try:
        data = paths.board_file(slug, key).read_bytes()
    except FileNotFoundError:
        return []
    posts: list[dict[str, Any]] = []
    for ln in data.splitlines():
        try:
            p = _cleaned(json.loads(ln))
        except ValueError:
            continue
        if isinstance(p, dict) and isinstance(p.get("text"), str):
            posts.append(p)
    return posts


def _line(p: Mapping[str, Any]) -> str:
    who, kind = p.get("who") or "?", p.get("kind")
    text = "\n  ".join(p["text"].splitlines())  # indented: a post's own lines never pass for another post
    # a post moved from another factory names it: its agents are that factory's, not this one's
    src = f"[from {' '.join(str(p['from']).split())}] " if p.get("from") else ""
    if kind == "step":
        return f"{src}[{who}] {text}"
    if kind in ("person", "meeting", "decision", "handoff"):
        return f"{src}[{kind}] {text}"
    return f"{src}[{who} posted] {text}"


def render(posts: Sequence[Mapping[str, Any]], limit: int = PROMPT_MAX) -> str:
    """The board as a prompt shows it, one post per line: the newest posts that fit in `limit` bytes of UTF-8, with
    their names, indents and the note saying how many earlier ones were cut (a limit too small for the note aside)."""
    kept: list[str] = []
    size = -1  # n lines take n - 1 newlines
    for p in reversed(posts):
        line = _line(p)
        if size + 1 + (n := len(line.encode())) > limit:
            break
        kept.append(line)
        size += 1 + n
    while len(kept) < len(posts):  # the note takes the room of the oldest posts kept, if it has to
        note = f"({len(posts) - len(kept)} earlier posts cut; the whole board is in the factory view)"
        if not kept or size + 1 + len(note) <= limit:  # the note is ASCII: a byte a character
            kept.append(note)
            break
        size -= 1 + len(kept.pop().encode())
    return "\n".join(kept[::-1])


def post_command(slug: str, key: str, step: int) -> str:
    """The exact command an agent posts with, as its task's step `step`."""
    s, k = paths.clean_names(slug, key)
    return f"ai-fact board post {s} {k or '-'} {step}"


def allow_rule(slug: str, key: str, step: int) -> str:
    """The one extra rule an agent step gets: its own task's board, as its own step. The names are the
    cleaned ones, so a ticket key cannot widen it."""
    return f"Bash({post_command(slug, key, step)} *)"


def _who(slug: str, n: int) -> str:
    """Step n's name in the run spec: an agent posts as its step, never under a name it picks."""
    try:
        steps = json.loads(paths.run_spec(slug).read_text()).get("steps") or []
        step = steps[n - 1] if n > 0 else {}
    except (OSError, ValueError, IndexError):
        step = {}
    return str(step.get("name") or step.get("who") or f"step {n}")


def _refuse(why: str) -> NoReturn:
    print(why, file=sys.stderr)
    sys.exit(2)


def main(argv: list[str]) -> None:
    if not argv:
        print(__doc__)
        return
    cmd = argv[0]
    if not ((cmd == "show" and len(argv) == 3) or (cmd == "post" and len(argv) >= 4)):
        _refuse(USAGE)
    slug, key = paths.clean_names(argv[1], argv[2])  # '-' is no ticket
    if cmd == "show":
        print(render(read(slug, key), limit=10**9) or "(the board is empty)")
        return
    try:
        n = int(argv[3])
    except ValueError:
        _refuse("step must be a number")
    try:
        post(slug, key, _who(slug, n), " ".join(argv[4:]), step=n)
    except ValueError as e:
        _refuse(str(e))
    print(f"posted to the board of {slug}" + (f" {key}" if key else ""))
