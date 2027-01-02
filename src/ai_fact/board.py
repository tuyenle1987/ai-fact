"""A task's board: one per task (one factory, one ticket), where agents and the person post for the steps after them.

  ai-fact board post <slug> <KEY or -> <step> <text...>   post as that step of the run spec
  ai-fact board show <slug> <KEY or ->

The board is logs/<slug>__<KEY>.board.jsonl, or logs/<slug>.board.jsonl with no ticket, kept forever like
the run log. Each line is one post: at, who, step, kind (step for a step's reply, post for an agent's own
post, person, meeting, decision for what happens at the task's end, handoff for a task moved here) and text.
A post copied from another factory's board also holds from: the factory it was written in. Every post is kept
whole. A board too long for a prompt gets a summary of its oldest posts, saved beside it with .summary.json in
place of .jsonl (prompt_text).
"""

import contextlib
import datetime
import fcntl
import json
import os
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, NoReturn

from ai_fact import paths

POST_MAX = 4000  # the page's limit for a person's post
# a board in a prompt takes at most this many bytes of UTF-8, names, indents and notes included: a prompt goes to
# claude as one argument, which Linux caps at 128 KiB, and 60,000 characters of CJK text are 180,000 bytes
PROMPT_MAX = 60000
KEPT = ("person", "meeting", "decision", "handoff")  # what a summary never folds: shown whole after it
CUT = "(part of the summary cut here)"  # where a summary too long for its room lost its middle
SUMMARIZER = "You summarize a task's board for the agents working the task. Reply with the summary only."
SUMMARIZE = (
    "Summarize these older posts of a task's board for the agents working the task. Keep every finding, decision, "
    "must-fix item and open question, each with who posted it. Keep every link, ticket key, PR number, file path and "
    "number exactly as written. Write plain short sentences."
)
# what a summary must still name: a link, a ticket key, a PR number (#12, or /pull/12 in a link) and a file path.
# A key or a path starts only where a run of its characters does: tried inside one, they take time squared.
CODES = re.compile(
    r"https?://[^\s<>()\"'\[\]`*]+|(?<![A-Za-z0-9])[A-Z][A-Z0-9]+-\d+(?!\d)|#\d+(?!\d)|/pull/\d+(?!\d)"
    r"|(?<![\w.~/-])[\w.~-]*(?:/[\w.~-]+)+\.[A-Za-z0-9]+"
)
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
    """One post as the board keeps it: whole and cleaned, timed now. came_from, for a post copied from another
    factory's board: the factory it was written in."""
    rec = {
        "at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "who": who,
        "step": step,
        "kind": kind,
        "text": text,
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


def _fit(lines: Sequence[str], limit: int) -> str:
    """The newest lines that fit in `limit` bytes of UTF-8, one per line, with the note saying how many earlier ones
    were cut (a limit too small for the note aside)."""
    kept: list[str] = []
    size = -1  # n lines take n - 1 newlines
    for line in reversed(lines):
        if size + 1 + (n := len(line.encode())) > limit:
            break
        kept.append(line)
        size += 1 + n
    while len(kept) < len(lines):  # the note takes the room of the oldest lines kept, if it has to
        note = f"({len(lines) - len(kept)} earlier posts cut; the whole board is in the factory view)"
        if not kept or size + 1 + len(note) <= limit:  # the note is ASCII: a byte a character
            kept.append(note)
            break
        size -= 1 + len(kept.pop().encode())
    return "\n".join(kept[::-1])


def render(posts: Sequence[Mapping[str, Any]], limit: int = PROMPT_MAX) -> str:
    """The board as a prompt shows it, one post per line: the newest posts that fit in `limit` bytes of UTF-8, with
    their names, indents and the note saying how many earlier ones were cut (a limit too small for the note aside)."""
    return _fit([_line(p) for p in posts], limit)


def _size(lines: Sequence[str]) -> int:
    """The bytes of UTF-8 the lines take, one per line."""
    return sum(len(ln.encode()) for ln in lines) + len(lines) - 1


def _named(p: Mapping[str, Any]) -> dict[str, Any]:
    """p as a summary shows it: a step's reply also names its step (a moved one has no number)."""
    if p.get("kind") == "step" and type(p.get("step")) is int:
        return {**p, "who": f"{p.get('who') or '?'}, step {p['step']}"}
    return dict(p)


def _indent(text: str) -> str:
    """A summary's text as its block shows it: each line indented, so it never passes for a post."""
    return "".join(f"\n  {ln}" for ln in text.splitlines())


def _block(covers: int, text: str, posts: Sequence[Mapping[str, Any]]) -> list[str]:
    """The lines a summary of the board's first `covers` posts stands in for them with: its text, then what it never
    folds, in board order."""
    if not covers:
        return []
    kept: list[str] = []
    for p in posts[:covers]:
        if p.get("kind") in KEPT:
            kept.append(_line(p))
        elif p.get("kind") == "step":
            last = next((ln.strip() for ln in reversed(p["text"].splitlines()) if ln.strip()), "")
            if last:
                kept.append(_line({**_named(p), "text": last}))
    head = f"(a summary of the {covers} oldest posts, made by Claude: the whole board is in the factory view)"
    # one line for _fit with the kept lines' header: a cut of the block never leaves that header on its own
    return [head + _indent(text) + ("\n(kept as written from those posts)" if kept else ""), *kept]


def _room(covers: int, posts: Sequence[Mapping[str, Any]], after: Sequence[str]) -> int:
    """The bytes of UTF-8 a summary's text may take in its block (_indent) with the lines after it, in PROMPT_MAX."""
    return PROMPT_MAX - _size([*_block(covers, "", posts), *after])


def _cut(text: str, room: int) -> str:
    """text whole if its block shows it in room bytes, else the most of its start and end that fit around a CUT line
    (that line alone when room holds no more). Each end stops at the nearest space on its line within 2,000 characters
    of the cut, so no link, key or path there is cut in two; a longer word (a line of CJK text, say) is cut where it
    falls. A text cut before is cut again around its CUT line."""
    if len(_indent(text).encode()) <= room:
        return text
    start, was, end = text.partition(f"\n{CUT}\n")
    a, z = (start.encode(), end.encode()) if was else (text.encode(), text.encode())
    best, lo, hi = CUT, 0, min(len(a), len(z)) if was else len(a) // 2
    while lo <= hi:  # the longer both ends, the longer the text: the longest that fits
        half = (lo + hi) // 2
        s = re.sub(r"[^\S\n]+\S{0,2000}\Z", "", a[:half].decode(errors="ignore")).rstrip()
        e = re.sub(r"\A\S{0,2000}[^\S\n]+", "", z[len(z) - half :].decode(errors="ignore")).lstrip()
        out = "\n".join(t for t in (s, CUT, e) if t)
        if len(_indent(out).encode()) <= room:
            best, lo = out, half + 1
        else:
            hi = half - 1
    return best


def _saved(f: Path, n: int) -> tuple[int, str]:
    """The saved summary as (how many posts it covers, its text) when it fits a board of n posts, else (0, "")."""
    try:
        s = json.loads(f.read_text())
    except (OSError, ValueError):
        return 0, ""
    if isinstance(s, dict) and type(s.get("covers")) is int and 0 < s["covers"] <= n and isinstance(s.get("text"), str):
        return s["covers"], clean(s["text"])
    return 0, ""


def _ends(text: str) -> str:
    """A post as the summary call gets it: one over 20,000 bytes of UTF-8 as its first and last 10,000."""
    b = text.encode()
    if len(b) <= 20000:
        return text
    head, tail = b[:10000].decode(errors="ignore"), b[-10000:].decode(errors="ignore")
    return f"{head}\n({len(b) - len(head.encode()) - len(tail.encode()):,} bytes cut here)\n{tail}"


def _codes(texts: Iterable[str]) -> list[str]:
    """Each link, ticket key, PR number (as #12) and file path in texts, once, in the order first seen."""
    seen: dict[str, None] = {}
    for t in texts:
        for m in CODES.finditer(t):
            c = m[0].rstrip(".,;:!?_") if m[0].startswith("http") else m[0]
            seen.setdefault("#" + c[6:] if c.startswith("/pull/") else c, None)
    return list(seen)


def _names(text: str, code: str) -> bool:
    """Whether text names code as written: #12 is also named by a /pull/12 link, and ABC-12 is not named by ABC-123."""
    if code.startswith("#"):
        return re.search(rf"(?:#|/pull/){code[1:]}(?!\d)", text) is not None
    return re.search(rf"(?<!\w){re.escape(code)}(?!\w)", text) is not None


def _summarize(old: str, fold: Sequence[Mapping[str, Any]]) -> str:
    """One Claude call with no tools, no MCP and no saved session: a summary of the old summary and the posts in
    fold, with each code they name that it left out put back at its end."""
    from ai_fact import playbooks  # here, not at the top: playbooks imports claude, which imports this module

    posts = "\n".join(_line(_named({**p, "text": _ends(p["text"])})) for p in fold)
    before = [f"The summary of the posts before these:\n{old}"] if old else []
    prompt = "\n\n".join([SUMMARIZE, *before, f"The posts, oldest first:\n{posts}"])
    made = clean(playbooks.claude(prompt, system=SUMMARIZER, tag="board"))
    if not made:
        raise RuntimeError("it answered nothing")
    missing: list[str] = []
    for code in _codes([old, *(p["text"] for p in fold)]):
        if not _names(made + "\n" + ", ".join(missing), code):
            missing.append(code)
    return made + (f"\nAlso named in these posts: {', '.join(missing)}" if missing else "")


def _save(f: Path, covers: int, text: str) -> None:
    """Write the summary whole or not at all: a temp file in the same folder, then a rename over the old one."""
    tmp = f.with_name(f".{f.name}.{os.getpid()}.tmp")
    at = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        tmp.write_text(json.dumps({"covers": covers, "text": text, "at": at}))
        os.replace(tmp, f)
    except OSError as e:  # shown anyway: the next read makes it again
        print(f"(could not save the board's summary: {e})", flush=True)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)


def prompt_text(slug: str, key: str, extra: Sequence[Mapping[str, Any]] = ()) -> str:
    """The board as every prompt reads it: all its posts, then extra (posts it could not take), as render() joins them,
    in at most PROMPT_MAX bytes of UTF-8. Past that, a summary of the oldest posts stands in for them, saved beside
    the board and made again only when it and the posts after it no longer fit."""
    posts = read(slug, key)
    lines = [_line(p) for p in [*posts, *extra]]
    if _size(lines) <= PROMPT_MAX:
        return "\n".join(lines)
    f = paths.board_file(slug, key).with_suffix(".summary.json")
    covers, old = _saved(f, len(posts))
    shown = _block(covers, old, posts) + lines[covers:]
    if covers and _size(shown) <= PROMPT_MAX:
        return "\n".join(shown)
    # a new one leaves whole the newest posts that fit in half the limit, with extra, which is never folded
    m, size = len(posts), _size(lines[len(posts) :])
    while m > covers and size + 1 + len(lines[m - 1].encode()) <= PROMPT_MAX // 2:
        m -= 1
        size += 1 + len(lines[m].encode())
    fold = [p for p in posts[covers:m] if p.get("kind") not in KEPT]
    if not fold:  # nothing new to fold: the saved one, cut to the room the posts after it leave
        return _fit(_block(covers, _cut(old, _room(covers, posts, lines[covers:])), posts) + lines[covers:], PROMPT_MAX)
    room = _room(m, posts, lines[m:])
    if room < len(_indent(CUT).encode()):  # what is kept as written leaves no room to show a new one: none is made
        return _fit(_block(m, CUT, posts) + lines[m:], PROMPT_MAX)
    try:
        made = _cut(_summarize(old, fold), room)  # saved as shown, so the next read can use it again
    except Exception as e:  # no claude, an error reply, or killed at the 15-minute cap: the next read tries again
        print(f"(could not summarize the board: {e})", flush=True)
        return _fit(lines, PROMPT_MAX)
    _save(f, m, made)
    return _fit(_block(m, made, posts) + lines[m:], PROMPT_MAX)  # the last guard: the limit always holds


def post_command(slug: str, key: str, step: int) -> str:
    """The exact command an agent posts with, as its task's step `step`."""
    s, k = paths.clean_names(slug, key)
    return f"ai-fact board post {s} {k or '-'} {step}"


def allow_rule(slug: str, key: str, step: int) -> str:
    """The one board rule an agent step gets: its own task's board, as its own step. The names are the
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
