"""A task's numbers, measured from times the code wrote down: the orchestrator's lines in runs/progress.jsonl
(never one an agent wrote with `ai-fact progress`) and the task's board.

A task's life starts after the previous finished run (who done, status done or moved) of the same factory and
ticket, and ends with its own. Its numbers: total_s, waiting_s (every gap after a needs-you line), step_<n>_s (every gap after
a running line of step n), time_to_pr_s (to the first PR link posted in the life; missing without one) and
review_rounds (the loop rounds the orchestrator counted, over every run of the task). save() keeps a finished
task's numbers once per life in table task_stats of the memory database; typical() is each number's median
over the factory's last finished tasks.
"""

import contextlib
import datetime
import itertools
import json
import math
import re
import sqlite3
import statistics
from collections.abc import Mapping
from typing import Any

from ai_fact import board, paths

PR_LINK = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")
LABELS = {
    "total_s": "total time",
    "time_to_pr_s": "time to PR",
    "waiting_s": "waiting on a person",
    "review_rounds": "review rounds",
}


def _time(at: Any) -> float | None:
    try:
        return datetime.datetime.fromisoformat(at).timestamp()
    except (TypeError, ValueError):
        return None


def _finished(line: Mapping[str, Any]) -> bool:
    # a task that moved on to another factory finished in this one: a ticket that comes back is a new task
    return line.get("who") == "done" and line.get("status") in ("done", "moved")


def _task(slug: str, key: str) -> tuple[float, list[dict[str, Any]]]:
    """When this task began (the ticket's previous task finished; -inf for its first) and its progress lines since.
    A task's own done line ends its life instead of starting the next one, so a task measured right after it
    finished is still there."""
    try:
        # ponytail: reads all of progress.jsonl on every call; index lines by task if it grows past a few MB
        data = paths.progress_file().read_bytes()
    except FileNotFoundError:
        return -math.inf, []
    lines: list[dict[str, Any]] = []
    for ln in data.splitlines():
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        mine = isinstance(r, dict) and r.get("slug") == slug and r.get("key") == key
        # the orchestrator's lines only: an agent can write any line it likes with `ai-fact progress`
        if mine and r.get("from") == "orchestrator" and _time(r.get("at")) is not None:
            lines.append(r)
    ends = [i for i, r in enumerate(lines[:-1]) if _finished(r)]
    return (_time(lines[ends[-1]]["at"]) or -math.inf, lines[ends[-1] + 1 :]) if ends else (-math.inf, lines)


def life(slug: str, key: str) -> list[dict[str, Any]]:
    """This task's progress lines: the ones after the ticket's previous finished run, up to and with the task's own
    done line once it has finished."""
    return _task(slug, key)[1]


def posts(slug: str, key: str) -> list[dict[str, Any]]:
    """This task's posts on the ticket's board: the ones after its previous task finished. A post with no time
    stays, since no task can be told for it."""
    began = _task(slug, key)[0]
    return [p for p in board.read(slug, key) if (t := _time(p.get("at"))) is None or t > began]


def measure(slug: str, key: str, rounds: int = 0, until: str | None = None) -> dict[str, float]:
    """This task's numbers so far. `until` (usually now) closes the gap after the last line of a task still
    going; a finished task ends at its done line. `rounds` is the running orchestrator's own count."""
    timed = [(r, t) for r in life(slug, key) if (t := _time(r.get("at"))) is not None]
    if not timed:
        return {}
    start, last = timed[0][1], timed[-1][1]
    going = not _finished(timed[-1][0])
    stop = max(last, _time(until) or last) if going and until else last
    # each line holds its run's loop count, and a re-run that starts over (its cursor lost) counts from 0 again: a
    # drop closes a run's count, and the running orchestrator's `rounds` may be ahead of its last line
    counts = [r["rounds"] for r, _ in timed if isinstance(r.get("rounds"), int)]
    done = sum(a for a, b in itertools.pairwise(counts) if b < a)
    out = {"total_s": stop - start, "waiting_s": 0.0, "review_rounds": float(done + max([rounds, *counts[-1:]]))}
    for (r, t), nxt in zip(timed, [t for _, t in timed[1:]] + [stop], strict=True):
        if r.get("status") == "needs-you":
            out["waiting_s"] += nxt - t
        elif r.get("status") == "running" and isinstance(r.get("step"), int):
            name = f"step_{r['step']}_s"
            out[name] = out.get(name, 0.0) + nxt - t
    for p in board.read(slug, key):
        if p.get("from") or p.get("kind") == "handoff":  # a move's note or copy: the PR is the factory before's
            continue
        when = _time(p.get("at"))
        if when is not None and start <= when <= (math.inf if going else last) and PR_LINK.search(p["text"]):
            out["time_to_pr_s"] = when - start
            break
    return out


def _conn() -> sqlite3.Connection:
    db = paths.db_file()
    db.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(db)
    c.execute("PRAGMA busy_timeout=3000")
    c.execute(
        "CREATE TABLE IF NOT EXISTS task_stats("
        "id INTEGER PRIMARY KEY, slug TEXT, key TEXT, started TEXT, name TEXT, value REAL, at TEXT)"
    )
    c.execute("CREATE INDEX IF NOT EXISTS idx_task_stats ON task_stats(slug, name, at)")
    return c


def save(slug: str, key: str, numbers: Mapping[str, float], started: str) -> bool:
    """Keep a finished task's numbers, one row each, once per life: False when this life was saved before."""
    with contextlib.closing(_conn()) as c, c:
        c.execute("BEGIN IMMEDIATE")  # check and write as one: two runs of a no-ticket task ending at once
        seen = c.execute("SELECT 1 FROM task_stats WHERE slug=? AND key=? AND started=?", (slug, key, started))
        if seen.fetchone():
            return False
        at = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        c.executemany(
            "INSERT INTO task_stats(slug, key, started, name, value, at) VALUES(?,?,?,?,?,?)",
            [(slug, key, started, name, float(v), at) for name, v in numbers.items()],
        )
    return True


def typical(slug: str, n: int = 20) -> dict[str, float]:
    """Each number's median over the factory's last n saved tasks."""
    with contextlib.closing(_conn()) as c:
        rows = c.execute(
            "SELECT name, value FROM task_stats WHERE slug=? AND (key, started) IN (SELECT key, started"
            " FROM task_stats WHERE slug=? GROUP BY key, started ORDER BY MAX(id) DESC LIMIT ?)",
            (slug, slug, n),
        ).fetchall()
    values: dict[str, list[float]] = {}
    for name, v in rows:
        values.setdefault(name, []).append(v)
    return {name: statistics.median(vs) for name, vs in values.items()}


def _shown(name: str, v: float) -> str:
    """A number as a person reads it: review rounds as a count, the rest as a duration."""
    if name == "review_rounds":
        return f"{v:g}"
    s = int(v)
    if s < 60:
        return f"{s}s"
    return f"{s // 60}m" if s < 3600 else f"{s // 3600}h {s % 3600 // 60:02d}m"


def describe(numbers: Mapping[str, float], typical: Mapping[str, float] | None = None) -> str:
    """The numbers one per line, each with its typical value when there is one."""
    if not numbers:
        return "(not measured)"
    steps = sorted((n for n in numbers if n.startswith("step_")), key=lambda n: int(n[5:-2]))
    lines = []
    for name in [*(n for n in LABELS if n in numbers), *steps]:
        line = f"- {LABELS.get(name) or 'step ' + name[5:-2]}: {_shown(name, numbers[name])}"
        if typical and name in typical:
            line += f" (typical {_shown(name, typical[name])})"
        lines.append(line)
    return "\n".join(lines)
