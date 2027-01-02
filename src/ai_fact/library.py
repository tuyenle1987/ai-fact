"""The playbook library: every SKILL.md in the skills folder, found by what it is for.

library.db in the data dir holds one row per SKILL.md (slug, name, description, mtime) and an FTS5 index over
name and description. It is a cache of the skills folder: delete it and the next refresh builds it again.
"""

import contextlib
import re
import sqlite3
import time
from collections.abc import Iterable

from ai_fact import paths, playbooks

EVERY = 60.0  # seconds: an unforced refresh (search, total) rescans at most this often in one process
_refreshed: dict[tuple[str, str], float] = {}  # (library.db, skills folder) -> when refresh() last ran on them

SCHEMA = """
CREATE TABLE IF NOT EXISTS skills(id INTEGER PRIMARY KEY, slug TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
    description TEXT NOT NULL, mtime INTEGER NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS skills_fts USING fts5(name, description);
"""
# a word in the name weighs 10 times one in the description; ties go by name
RANKED = """SELECT s.slug, s.name, s.description FROM skills_fts JOIN skills s ON s.id = skills_fts.rowid
    WHERE skills_fts MATCH ? ORDER BY bm25(skills_fts, 10.0, 1.0), s.name COLLATE NOCASE, s.slug LIMIT ?"""
BY_NAME = "SELECT slug, name, description FROM skills ORDER BY name COLLATE NOCASE, slug LIMIT ?"


class NotFound(LookupError):
    """No such playbook, or one whose SKILL.md is outside the skills folder: the route answers 404."""


def _conn() -> sqlite3.Connection:
    db = paths.library_db()
    db.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(db)
    c.execute("PRAGMA busy_timeout=3000")
    c.executescript(SCHEMA)
    return c


def _drop(c: sqlite3.Connection, slug: str) -> None:
    c.execute("DELETE FROM skills_fts WHERE rowid IN (SELECT id FROM skills WHERE slug = ?)", (slug,))
    c.execute("DELETE FROM skills WHERE slug = ?", (slug,))


# ponytail: a full stat scan of the skills folder each time. Measured over 10,000 SKILL.md: 0.5 to 0.7 s with no
# change, where the glob and stat alone took 0.49 to 0.51 s; a first build 1.6 to 2.1 s, or 12 to 23 s over files
# just written, where a bare read of them took 21 to 23 s. Past that: watch the folder, or refresh in the background.
def refresh(force: bool = False) -> int:
    """Bring library.db up to the skills folder: read each SKILL.md that is new or whose mtime changed, drop the
    rows of the ones gone. Unforced, it does nothing when it ran in the last EVERY seconds. Returns files read."""
    key = (str(paths.library_db()), str(paths.skills_dir()))
    if not force and key in _refreshed and time.monotonic() - _refreshed[key] < EVERY:
        return 0
    with contextlib.closing(_conn()) as c, c:
        known = dict(c.execute("SELECT slug, mtime FROM skills").fetchall())
        found: set[str] = set()
        fresh: list[tuple[str, str, str, int]] = []
        for f in paths.skills_dir().glob("*/SKILL.md"):
            slug = f.parent.name
            try:
                mtime = f.stat().st_mtime_ns
                if known.get(slug) != mtime:
                    with f.open(errors="replace") as text:  # the first 8000 characters, as list_skills reads
                        fresh.append((slug, *playbooks.skill_meta(text.read(8000), slug), mtime))
            except OSError:  # gone since the glob, a folder, a broken link: not a playbook to list
                continue
            found.add(slug)
        # every read is done: the write lock, taken at the first write, is held only for the writes
        for slug, name, desc, mtime in fresh:
            _drop(c, slug)
            row = c.execute(
                "INSERT INTO skills(slug, name, description, mtime) VALUES (?, ?, ?, ?)", (slug, name, desc, mtime)
            ).lastrowid
            c.execute("INSERT INTO skills_fts(rowid, name, description) VALUES (?, ?, ?)", (row, name, desc))
        for slug in known.keys() - found:
            _drop(c, slug)
    _refreshed[key] = time.monotonic()
    return len(fresh)


def search(q: str, n: int, exclude: Iterable[str] = ()) -> list[dict[str, str]]:
    """The n playbooks that fit q best, best first, without exclude's slugs. With no word in q, the first n by name."""
    refresh()
    # each run of letters and digits, quoted, so nothing in q is read as FTS5 syntax; any one word matches
    words = " OR ".join(f'"{w}"' for w in dict.fromkeys(re.findall(r"[^\W_]+", q)))
    skip = set(exclude)
    with contextlib.closing(_conn()) as c:
        rows = c.execute(RANKED, (words, n + len(skip))) if words else c.execute(BY_NAME, (n + len(skip),))
        return [{"slug": s, "name": name, "description": desc} for s, name, desc in rows if s not in skip][:n]


def total() -> int:
    """How many playbooks the library holds."""
    refresh()
    with contextlib.closing(_conn()) as c:
        return int(c.execute("SELECT COUNT(*) FROM skills").fetchone()[0])


def read(slug: str) -> str:
    """A playbook's SKILL.md as the file holds it, by the slug the library lists: its folder's name as it is.
    Refused, as the runner refuses a skillPath, when it resolves outside the skills folder: a link there may point
    anywhere."""
    s = slug if slug.isprintable() else repr(slug)  # as an error shows it: one line, whatever the slug holds
    if slug in ("", ".", "..") or "/" in slug or "\0" in slug:  # one folder's name, never a path
        raise NotFound(f"no playbook {s} in the library")
    root = paths.skills_dir().resolve()
    f = (root / slug / "SKILL.md").resolve()
    try:
        f.relative_to(root)
    except ValueError:
        raise NotFound(f"refusing {s}: its SKILL.md is outside the skills folder") from None
    if not f.is_file():
        raise NotFound(f"no playbook {s} in the library")
    return f.read_text(errors="replace")
