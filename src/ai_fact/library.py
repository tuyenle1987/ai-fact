"""The playbook library: every SKILL.md in the skills folder, found by what it is for.

library.db in the data dir holds one row per SKILL.md (slug, name, description, mtime), an FTS5 index over
name and description, and, when memory's embedder loads, a vector of each row's name and description with that
embedder's name. It is a cache of the skills folder: delete it and the next refresh builds it again.
"""

import contextlib
import os
import re
import sqlite3
import stat
import time
from collections.abc import Iterable
from pathlib import Path

from ai_fact import memory, paths, playbooks

EVERY = 60.0  # seconds: an unforced refresh (search, total) rescans at most this often in one process
_refreshed: dict[tuple[str, str], float] = {}  # (library.db, skills folder) -> when refresh() last ran on them

SCHEMA = """
CREATE TABLE IF NOT EXISTS skills(id INTEGER PRIMARY KEY, slug TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
    description TEXT NOT NULL, mtime INTEGER NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS skills_fts USING fts5(name, description);
CREATE TABLE IF NOT EXISTS vectors(id INTEGER PRIMARY KEY, embedder TEXT NOT NULL, vec BLOB NOT NULL);
"""
# a word in the name weighs 10 times one in the description; ties go by name
RANKED = """SELECT s.slug, s.name, s.description FROM skills_fts JOIN skills s ON s.id = skills_fts.rowid
    WHERE skills_fts MATCH ? ORDER BY bm25(skills_fts, 10.0, 1.0), s.name COLLATE NOCASE, s.slug LIMIT ?"""
BY_NAME = "SELECT slug, name, description FROM skills ORDER BY name COLLATE NOCASE, slug LIMIT ?"
UNEMBEDDED = """SELECT s.slug, s.name, s.description FROM skills s LEFT JOIN vectors v ON v.id = s.id AND v.embedder = ?
    WHERE v.id IS NULL"""
NEAR = "SELECT s.slug, s.name, s.description, v.vec FROM vectors v JOIN skills s ON s.id = v.id WHERE v.embedder = ?"
SHARED = (
    "SELECT s.slug FROM skills_fts JOIN skills s ON s.id = skills_fts.rowid WHERE skills_fts MATCH ? AND s.slug IN ({})"
)
# 66 common English words: they say little of what a playbook is for, and as a prefix "the" would find "theme"
_COMMON = (
    "an the this that these those it its me my we us our you your he his she her they them their what which who how "
    "and or but if then than so when as at by for from in into of on out to up with about is are was were be been "
    "do does did has have had can will not no all any"
)
STOP_WORDS = frozenset(_COMMON.split())
DEPTH = 30  # how many of the best each list, words and meaning, gives the merge
WIDE = 300  # ponytail: the two-word rule checks only the best 300 by words; raise it if a long list comes up short
RRF_K = 60  # reciprocal rank fusion: a playbook scores 1 / (RRF_K + its rank) in each list it is in
# the least cosine a meaning match needs. From tests/fixtures/library_eval with potion-base-8M: no no-fit case came
# nearer a playbook than 0.4695, and at 0.48 the fit cases kept the 38 of 40 top-5 hits words alone gave
FLOOR = 0.48


class NotFound(LookupError):
    """No such playbook, one that cannot be read, or one whose SKILL.md links out of its folder: the route answers
    404, the command prints it."""


def _conn() -> sqlite3.Connection:
    db = paths.library_db()
    db.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(db)
    c.execute("PRAGMA busy_timeout=3000")
    c.executescript(SCHEMA)
    return c


def _drop(c: sqlite3.Connection, slug: str) -> None:
    c.execute("DELETE FROM skills_fts WHERE rowid IN (SELECT id FROM skills WHERE slug = ?)", (slug,))
    c.execute("DELETE FROM vectors WHERE id IN (SELECT id FROM skills WHERE slug = ?)", (slug,))
    c.execute("DELETE FROM skills WHERE slug = ?", (slug,))


def _shown(slug: str) -> str:
    return slug if slug.isprintable() else repr(slug)  # as an error shows it: one line, whatever the slug holds


def _skill_md(slug: str) -> tuple[Path, os.stat_result]:
    """The SKILL.md of <skills folder>/<slug> and its stat, for read and for the listing alike. The folder may be a
    link, as Claude Code loads one; its SKILL.md must be a file in that folder once the folder's link is followed."""
    s = _shown(slug)
    if slug in ("", ".", "..") or "/" in slug or "\0" in slug:  # one folder's name, never a path
        raise NotFound(f"no playbook {s} in the library")
    f = paths.skills_dir() / slug / "SKILL.md"
    try:
        st = f.lstat()  # through the folder's link, not the SKILL.md's own: a folder loop or a locked one raises here
        if stat.S_ISLNK(st.st_mode):
            st = f.stat()
            if not f.resolve().is_relative_to(f.parent.resolve()):
                raise NotFound(f"refusing {s}: its SKILL.md links out of its folder")
    except (FileNotFoundError, NotADirectoryError):
        raise NotFound(f"no playbook {s} in the library") from None
    except OSError as e:
        raise NotFound(f"cannot read {s}: {e.strerror or e}") from None
    if not stat.S_ISREG(st.st_mode):
        raise NotFound(f"no playbook {s} in the library")
    return f, st


def _kind(emb: memory.Embedder) -> str:
    """The name kept with each vector. model2vec loads AI_FACT_MODEL, so its name holds the model: a new model embeds
    every row again, where vectors of two models would be compared."""
    return f"{emb[0]} {paths.embed_model()}" if emb[0] == "model2vec" else emb[0]


def _embed(emb: memory.Embedder | None, rows: list[tuple[str, str, str]]) -> tuple[str, list[bytes]] | None:
    """The embedder's name and a packed vector of each row's name and description, or None: no embedder, or it
    failed, or it gave another count of vectors."""
    if not emb or not rows:
        return None
    try:
        vecs = emb[1]([f"{name}: {desc}" for _, name, desc in rows])
        return (_kind(emb), [memory._pack(v) for v in vecs]) if len(vecs) == len(rows) else None
    except Exception:  # the library is a cache: a failed embedder leaves search to the words
        return None


# ponytail: a full stat and access scan of the skills folder each time. Measured over 10,000 SKILL.md: 0.7 to 0.8 s with
# no change, where the glob and stat alone took 0.48 to 0.55 s; a first build 1.6 to 2.1 s, or 12 to 23 s over files
# just written, where a bare read of them took 21 to 23 s. Past that: watch the folder, or refresh in the background.
def refresh(force: bool = False) -> int:
    """Bring library.db up to the skills folder: read each SKILL.md that is new or whose mtime changed, drop the
    rows of the ones gone or no longer readable, and embed each row with no vector from the embedder that loads now.
    Unforced, it does nothing when it ran in the last EVERY seconds. Returns files read."""
    key = (str(paths.library_db()), str(paths.skills_dir()))
    if not force and key in _refreshed and time.monotonic() - _refreshed[key] < EVERY:
        return 0
    emb = memory.get_embedder()
    with contextlib.closing(_conn()) as c, c:
        known = dict(c.execute("SELECT slug, mtime FROM skills").fetchall())
        found: set[str] = set()
        fresh: list[tuple[str, str, str, int]] = []
        for f in paths.skills_dir().glob("*/SKILL.md"):
            slug = f.parent.name
            try:
                mtime = _skill_md(slug)[1].st_mtime_ns
                if known.get(slug) != mtime:
                    with f.open(errors="replace") as text:  # the first 8000 characters, as list_skills reads
                        fresh.append((slug, *playbooks.skill_meta(text.read(8000), slug), mtime))
                elif not os.access(f, os.R_OK):  # unchanged, but read would refuse it: a chmod keeps the mtime
                    continue
            except (NotFound, OSError):  # gone since the glob, a folder, a broken link, a link out, unreadable
                continue
            found.add(slug)
        rows = [(slug, name, desc) for slug, name, desc, _ in fresh]
        if emb:  # and each row kept with no vector from this embedder
            new = {slug for slug, *_ in fresh}
            rows += [r for r in c.execute(UNEMBEDDED, (_kind(emb),)) if r[0] in found and r[0] not in new]
        vectors = _embed(emb, rows)
        # every read and the embedding are done: the write lock, taken at the first write, is held only for the writes
        for slug, name, desc, mtime in fresh:
            _drop(c, slug)
            row = c.execute(
                "INSERT INTO skills(slug, name, description, mtime) VALUES (?, ?, ?, ?)", (slug, name, desc, mtime)
            ).lastrowid
            c.execute("INSERT INTO skills_fts(rowid, name, description) VALUES (?, ?, ?)", (row, name, desc))
        for slug in known.keys() - found:
            _drop(c, slug)
        if vectors:
            by, packed = vectors
            c.executemany(
                "INSERT OR REPLACE INTO vectors(id, embedder, vec) SELECT id, ?, ? FROM skills WHERE slug = ?",
                [(by, vec, slug) for (slug, _, _), vec in zip(rows, packed, strict=True)],
            )
    _refreshed[key] = time.monotonic()
    return len(fresh)


def _words(q: str) -> list[str]:
    """q's words, lowercased, each once: runs of letters and digits, at least 2 long, and no stop word."""
    runs = (w.lower() for w in re.findall(r"[^\W_]+", q))
    return list(dict.fromkeys(w for w in runs if len(w) >= 2 and w not in STOP_WORDS))


def _term(w: str) -> str:
    """w quoted, so nothing in it is read as FTS5 syntax; a word of 3 or more also finds the longer words it starts."""
    return f'"{w}"*' if len(w) > 2 else f'"{w}"'


def _sharing(c: sqlite3.Connection, words: list[str], rows: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """The rows that share 2 of the words (the one, for a one-word query) or a word of their name. On the test set one
    shared word listed a playbook for all 8 steps that nothing fits; this lists one for 5, and keeps the 38 of 40."""
    if not rows:
        return rows
    need, held, named = min(2, len(words)), dict[str, int](), set[str]()
    q, slugs = SHARED.format(",".join("?" * len(rows))), [r[0] for r in rows]
    for w in words:
        for (s,) in c.execute(q, (_term(w), *slugs)):
            held[s] = held.get(s, 0) + 1
        named.update(s for (s,) in c.execute(q, (f"name : {_term(w)}", *slugs)))
    return [r for r in rows if held.get(r[0], 0) >= need or r[0] in named]


def _near(c: sqlite3.Connection, q: str, skip: set[str]) -> list[tuple[str, str, str]]:
    """The DEPTH rows nearest q in meaning, at or above FLOOR, best first; none with no embedder, or a failed one."""
    emb = memory.get_embedder()
    if not emb:
        return []
    try:
        qv = emb[1]([q])[0]
        rows = c.execute(NEAR, (_kind(emb),))
        scored = [(memory._cos(qv, memory._unpack(vec)), slug, name, desc) for slug, name, desc, vec in rows]
    except Exception:  # the library is a cache: a failed embedder leaves search to the words
        return []
    near = sorted((x for x in scored if x[0] >= FLOOR and x[1] not in skip), key=lambda x: (-x[0], x[2].lower(), x[1]))
    return [(slug, name, desc) for _, slug, name, desc in near[:DEPTH]]


def search(q: str, n: int, exclude: Iterable[str] = ()) -> list[dict[str, str]]:
    """The n playbooks that fit q best, best first, without exclude's slugs. A blank q lists the first n by name; q
    with no word left (only stop words, or nothing 2 letters long) lists none. With an embedder, the best DEPTH by
    words and the best DEPTH by meaning merge by reciprocal rank fusion."""
    refresh()
    skip = set(exclude)
    with contextlib.closing(_conn()) as c:
        if not q.strip():
            rows = [r for r in c.execute(BY_NAME, (n + len(skip),)) if r[0] not in skip]
        elif words := _words(q):
            hits = c.execute(RANKED, (" OR ".join(map(_term, words)), max(n, WIDE) + len(skip)))
            rows = _sharing(c, words, [r for r in hits if r[0] not in skip])[: max(n, DEPTH)]
            near = _near(c, q, skip)
            if near:
                score: dict[str, float] = {}
                for ranked in (rows[:DEPTH], near):
                    for rank, r in enumerate(ranked, 1):
                        score[r[0]] = score.get(r[0], 0.0) + 1 / (RRF_K + rank)
                merged = {r[0]: r for r in [*rows[:DEPTH], *near]}
                rows = sorted(merged.values(), key=lambda r: (-score[r[0]], r[1].lower(), r[0]))
        else:
            rows = []
    return [{"slug": s, "name": name, "description": desc} for s, name, desc in rows[:n]]


def total() -> int:
    """How many playbooks the library holds."""
    refresh()
    with contextlib.closing(_conn()) as c:
        return int(c.execute("SELECT COUNT(*) FROM skills").fetchone()[0])


def read(slug: str) -> str:
    """A playbook's SKILL.md as the file holds it, by the slug the library lists: its folder's name as it is."""
    f = _skill_md(slug)[0]
    try:
        return f.read_text(errors="replace")
    except OSError as e:
        raise NotFound(f"cannot read {_shown(slug)}: {e.strerror or e}") from None
