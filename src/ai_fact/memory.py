"""Per-agent memory for ai-fact, and its CLI (`ai-fact memory`).

Each agent remembers what it did (one row per action/run) and recalls it later by
MEANING (vector) or, when no embedder is installed, by recency + keyword — so the
tool still runs with zero extra deps and gets smarter when you add one.

Store:    SQLite at ~/.ai-fact/index.db (or $AI_FACT_DB), table `memory`.
Embedder: optional and LOCAL. The first of model2vec / fastembed /
          sentence-transformers that imports is used (none of them call out to a
          network at query time). Install one with the `vector` extra: ai-fact[vector].
"""

import array
import contextlib
import datetime
import json
import math
import sqlite3
import sys
import time
from collections.abc import Callable, Sequence
from typing import Any

from ai_fact import paths

Embed = Callable[[Sequence[str]], list[list[float]]]
Embedder = tuple[str, Embed]


def _conn() -> sqlite3.Connection:
    db = paths.db_file()
    db.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(db)
    c.execute("PRAGMA busy_timeout=3000")
    c.execute("""CREATE TABLE IF NOT EXISTS memory(
        id INTEGER PRIMARY KEY, agent TEXT, at TEXT, ts REAL,
        text TEXT, meta TEXT, kind TEXT, dim INTEGER, vec BLOB)""")
    with contextlib.suppress(sqlite3.OperationalError):
        c.execute("ALTER TABLE memory ADD COLUMN kind TEXT")  # migrate older dbs
    c.execute("CREATE INDEX IF NOT EXISTS idx_mem_agent ON memory(agent, ts)")
    return c


# ---- embedder (optional, local) -------------------------------------------
_embedder: Embedder | None = None
_resolved = False  # get_embedder() looked once; None then means no embedder is installed


def set_embedder(name: str, fn: Embed) -> None:
    """Inject an embedder (used by tests, or to force a specific model)."""
    global _embedder, _resolved
    _embedder, _resolved = (name, fn), True


def _rows(vectors: Any) -> list[list[float]]:
    return [[float(x) for x in v] for v in vectors]


def get_embedder() -> Embedder | None:
    global _embedder, _resolved
    if _resolved:
        return _embedder
    _resolved = True
    try:
        from model2vec import StaticModel

        m2v = StaticModel.from_pretrained(paths.embed_model())
        _embedder = ("model2vec", lambda ts: _rows(m2v.encode(list(ts))))
        return _embedder
    except Exception:
        pass
    try:
        from fastembed import TextEmbedding

        fe = TextEmbedding()
        _embedder = ("fastembed", lambda ts: _rows(fe.embed(list(ts))))
        return _embedder
    except Exception:
        pass
    try:
        from sentence_transformers import SentenceTransformer

        st = SentenceTransformer("all-MiniLM-L6-v2")
        _embedder = ("sentence-transformers", lambda ts: _rows(st.encode(list(ts))))
        return _embedder
    except Exception:
        pass
    _embedder = None
    return None


def _pack(vec: Sequence[float]) -> bytes:
    return array.array("f", vec).tobytes()


def _unpack(blob: bytes) -> array.array[float]:
    a = array.array("f")
    a.frombytes(blob)
    return a


def _cos(a: Sequence[float], b: Sequence[float]) -> float:
    s = na = nb = 0.0
    for x, y in zip(a, b, strict=False):
        s += x * y
        na += x * x
        nb += y * y
    return s / math.sqrt(na * nb) if na and nb else 0.0


# ---- public API ------------------------------------------------------------
MAX_TEXT = 20000  # store generously, but cap a single memory so one giant log can't bloat the db


def remember(agent: str, text: str, meta: dict[str, Any] | None = None, kind: str = "note") -> dict[str, Any]:
    """Store one memory for `agent` (kind: input/output/qa/note). Embeds if possible."""
    text = (text or "")[:MAX_TEXT]
    emb = get_embedder()
    vec, dim = None, 0
    if emb and text:
        try:
            v = emb[1]([text])[0]
            vec, dim = _pack(v), len(v)
        except Exception:
            vec, dim = None, 0
    now = datetime.datetime.now().astimezone()
    c = _conn()
    c.execute(
        "INSERT INTO memory(agent,at,ts,text,meta,kind,dim,vec) VALUES(?,?,?,?,?,?,?,?)",
        (agent, now.isoformat(timespec="seconds"), now.timestamp(), text, json.dumps(meta or {}), kind, dim, vec),
    )
    c.commit()
    c.close()
    return {"agent": agent, "kind": kind, "semantic": bool(vec)}


def forget(agent: str) -> None:
    """Delete every memory of `agent`, of every kind."""
    c = _conn()
    c.execute("DELETE FROM memory WHERE agent=?", (agent,))
    c.commit()
    c.close()


def recent_context(agent: str, query: str = "", days: int = 7, recent_k: int = 8, rel_k: int = 4) -> str:
    """A warm-start block for an agent: its last `days` of memory, plus items
    semantically relevant to `query` (the step it's about to do). Preloaded into
    the prompt so the agent starts with context instead of cold."""
    recent = recall(agent, "", k=recent_k, since_days=days).get("results", [])
    rel = recall(agent, query, k=rel_k).get("results", []) if query else []
    seen: set[tuple[Any, str]] = set()
    lines: list[str] = []

    def tk(r: dict[str, Any]) -> str:  # which ticket: tasks running at once share an agent's memory
        return str((r.get("meta") or {}).get("key") or "")

    for r in recent:
        seen.add((r.get("at"), r["text"][:40]))
        lines.append(f"- [{r.get('kind') or 'note'}{' ' + tk(r) if tk(r) else ''}] {r['text'][:200]}")
    rl = [
        f"- {'[' + tk(r) + '] ' if tk(r) else ''}{r['text'][:200]}"
        for r in rel
        if (r.get("at"), r["text"][:40]) not in seen
    ]
    out = ""
    if lines:
        out += f"Your recent work (last {days} days):\n" + "\n".join(lines) + "\n\n"
    if rl:
        out += "Relevant from your memory:\n" + "\n".join(rl) + "\n\n"
    return out


def recall(
    agent: str,
    query: str = "",
    k: int = 5,
    since_days: float | None = None,
    kinds: Sequence[str] | None = None,
    space: str | None = None,
    topic: str | None = None,
) -> dict[str, Any]:
    """Return this agent's most relevant memories. Semantic if embedded + a query is
    given; otherwise recency. Filter by a time window (since_days), kinds, and/or the
    knowledge-layer space/topic (stored in meta)."""
    c = _conn()
    sql = "SELECT at,ts,text,meta,kind,vec FROM memory WHERE agent=?"
    args: list[Any] = [agent]
    if since_days is not None:
        sql += " AND ts>=?"
        args.append(time.time() - float(since_days) * 86400)
    if kinds:
        sql += f" AND kind IN ({','.join('?' * len(kinds))})"
        args += list(kinds)
    rows = c.execute(sql + " ORDER BY ts DESC", args).fetchall()
    c.close()
    if space or topic:  # filter on the knowledge hierarchy before scoring/top-k

        def _mok(metastr: str | None) -> bool:
            m = json.loads(metastr or "{}")
            return (not space or m.get("space") == space) and (not topic or m.get("topic") == topic)

        rows = [r for r in rows if _mok(r[3])]

    def item(score: float | None, at: str, text: str, meta: str | None, kind: str | None) -> dict[str, Any]:
        return {"score": score, "at": at, "text": text, "kind": kind, "meta": json.loads(meta or "{}")}

    emb = get_embedder()
    if emb and query and any(r[5] for r in rows):
        try:
            qv = emb[1]([query])[0]
            scored = [(_cos(qv, _unpack(vec)), at, text, meta, kind) for at, ts, text, meta, kind, vec in rows if vec]
            scored.sort(key=lambda t: t[0], reverse=True)
            return {
                "mode": emb[0],
                "agent": agent,
                "results": [item(round(s, 3), at, text, m, kind) for s, at, text, m, kind in scored[:k]],
            }
        except Exception:
            pass

    terms = [t for t in query.lower().split() if len(t) > 2]
    out = []
    for at, _ts, text, meta, kind, _vec in rows:
        if terms and not any(t in text.lower() for t in terms):
            continue
        out.append(item(None, at, text, meta, kind))
        if len(out) >= k:
            break
    return {"mode": "recency/keyword", "agent": agent, "results": out}


def knowledge_tree(scope: str = "__system__") -> dict[str, Any]:
    """The knowledge layer as a MemPalace-like hierarchy: space -> topic -> count,
    newest first. Entries are the `kind='index'` rows the playbooks file."""
    c = _conn()
    rows = c.execute("SELECT meta, at FROM memory WHERE agent=? AND kind='index' ORDER BY ts DESC", (scope,)).fetchall()
    c.close()
    tree: dict[str, Any] = {}
    for meta, at in rows:
        m = json.loads(meta or "{}")
        sp = (m.get("space") or "unfiled").strip() or "unfiled"
        tp = (m.get("topic") or "general").strip() or "general"
        s = tree.setdefault(sp, {"count": 0, "latest": at, "topics": {}})
        s["count"] += 1
        t = s["topics"].setdefault(tp, {"count": 0, "latest": at})
        t["count"] += 1
    return {"scope": scope, "spaces": tree}


# ---- CLI: ai-fact memory -------------------------------------------------------
USAGE = """Per-agent memory CLI — what agents (and the runner) call.

  ai-fact memory remember <agent> <text...>
  ai-fact memory recall   <agent> <query...> [-k N] [--since-days D]
  ai-fact memory status

An agent recalls at the start of a task and the runner logs the outcome at the end,
so each agent builds up "what I did" over time. Semantic recall turns on once a local
embedder is installed (the vector extra: ai-fact[vector]); until then it's recency + keyword.
"""


def main(argv: list[str] | None = None) -> None:
    a = sys.argv[1:] if argv is None else argv
    if not a:
        print(USAGE)
        return
    cmd = a[0]

    if cmd == "status":
        emb = get_embedder()
        print(f"memory db: {paths.db_file()}")
        print(f"embedder : {emb[0] if emb else 'none (recency/keyword) — install ai-fact[vector] for vector'}")
        return

    if len(a) < 2:
        print("need an agent name", file=sys.stderr)
        sys.exit(2)
    agent = a[1]
    rest = a[2:]

    if cmd == "remember":
        text = " ".join(rest)
        if not text:
            print("nothing to remember", file=sys.stderr)
            sys.exit(2)
        print(json.dumps(remember(agent, text)))
        return

    if cmd == "recall":
        k, terms = 5, list[str]()
        since: float | None = None
        i = 0
        while i < len(rest):
            if rest[i] == "-k":
                k = int(rest[i + 1])
                i += 2
            elif rest[i] == "--since-days":
                since = float(rest[i + 1])
                i += 2
            else:
                terms.append(rest[i])
                i += 1
        res = recall(agent, " ".join(terms), k=k, since_days=since)
        if not res["results"]:
            print(f"({agent}: no memory yet)")
            return
        print(f"# {agent} memory ({res['mode']}):")
        for r in res["results"]:
            sc = f"{r['score']:.2f} " if r["score"] is not None else ""
            kind = f"<{r.get('kind') or 'note'}> "
            print(f"[{r['at']}] {kind}{sc}{r['text']}")
        return

    print(f"unknown command: {cmd}", file=sys.stderr)
    sys.exit(2)
