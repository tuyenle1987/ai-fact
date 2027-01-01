"""Runs: start one as a detached `ai-fact run` process, and read what runs leave behind.

The server keeps no run state: the run's log (its first line holds the runner's pid), runs.jsonl and
progress.jsonl are the state. A restarted server still follows a run an earlier one started, and still
refuses a second start of a running ticket or of discovery / pruning.
"""

import contextlib
import datetime
import fcntl
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from typing import Any

from ai_fact import paths, runner
from ai_fact.services.names import clean_key, clean_slug

PIPELINE = ("playbook-miner", "playbook-pruner")  # discover / prune: one at a time (one lock in playbooks.py)
START = threading.Lock()  # one run start at a time in this process; starting() holds it
HELD = threading.local()  # whether this thread is inside starting()
LOG_CAP = 200000  # characters of a log the page gets
# ponytail: since adds at most the 5000 newest lines timed from it on, so a task still open after more runs than that
# ended misses its own line; send the open tasks' slugs and keys instead if that bites. With a since, history parses
# every line of runs.jsonl on each call: about 0.1 s at 100,000 lines.
SINCE_MAX = 5000


@contextlib.contextmanager
def starting() -> Iterator[None]:
    """One run start at a time in this data dir: check, start, wait for its first log line. START, then a lock file,
    since a moving task's orchestrator starts runs too, and two starts of one ticket at once would both pass the
    check. A thread already inside goes on: a move holds it across its own checks and its start_run."""
    if getattr(HELD, "on", False):
        yield
        return
    with START:
        paths.runs_dir().mkdir(parents=True, exist_ok=True)
        with open(paths.start_lock(), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            HELD.on = True
            try:
                yield
            finally:
                HELD.on = False


def pipeline_running() -> bool:
    return any(runner.latest_run(s)[1] for s in PIPELINE)


def start_run(slug: str | None, key: str | None = "", context: str | None = None) -> dict[str, Any]:
    """Fire the runner in the background; the board polls /api/runs for the result."""
    slug = clean_slug(slug)
    key = clean_key(key)
    spec = paths.run_spec(slug)
    if not spec.exists():
        return {"ok": False, "error": f"{slug} is not installed yet — click Install first."}
    with starting():
        if slug in PIPELINE and pipeline_running():
            return {"ok": False, "error": "discovery or pruning is already running: its log is in the corner"}
        if key and runner.latest_run(slug, key)[1]:  # a second run of one ticket would do every step twice
            return {"ok": False, "error": f"{key} is already running in {slug}"}
        paths.logs_dir().mkdir(parents=True, exist_ok=True)
        argv = [sys.executable, "-m", "ai_fact", "run", slug]
        if key:
            argv.append(key)
        ctx = str(context or "").strip()[:2000]  # the UI's "Run it on" box
        env = dict(os.environ, **{paths.CONTEXT_ENV: ctx}) if ctx else None
        with open(paths.log_file(slug, key), "a") as log:  # the child keeps its own copy of the handle
            # in the data dir: `-m` puts the cwd first on sys.path, and wherever serve was started may shadow a module
            p = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT, env=env, cwd=paths.data_dir())
        threading.Thread(target=p.wait, daemon=True).start()  # reap it: a dead run must not look alive

        def marked() -> bool:  # the ticket's newest run in its log is this one
            return runner.latest_run(slug, key)[0].split("\n", 1)[0].endswith(f" pid={p.pid} ===")

        # up to 5s: the next start and the page's first poll must see THIS run
        for _ in range(50 if slug in PIPELINE or key else 0):
            if p.returncode is not None or marked():
                break
            time.sleep(0.1)
        # a ticket's runner that failed before its first log line never ran: a run outside this lock marked the
        # ticket first (the runner refuses a second one), or it crashed. Its output is at the end of the log.
        if key and p.returncode and not marked():
            busy = runner.latest_run(slug, key)[1]
            why = "is already running in" if busy else f"stopped (exit code {p.returncode}) before it started in"
            return {"ok": False, "error": f"{key} {why} {slug}"}
    return {"ok": True, "started": slug, "key": key}


def _at_ms(line: str) -> float | None:
    """The time in a runs.jsonl line's `at`, in ms since the epoch; None when it holds no ISO time."""
    try:
        return datetime.datetime.fromisoformat(json.loads(line)["at"]).timestamp() * 1000
    except Exception:
        return None


def history(n: int = 200, since_ms: float | None = None) -> list[Any]:
    """The last n lines of runs.jsonl, one per finished run; a line that isn't JSON is skipped. With since_ms, also
    every line timed at or after it (ms since the epoch), so the page still sees the line of a task it follows after
    200 other runs ended. In file order, each line once."""
    f = paths.runs_log()
    if not f.exists():
        return []
    lines = f.read_text().splitlines()
    keep = set(range(len(lines))[-n:])  # as before: a line with no time in it still shows while it is this recent
    if since_ms is not None:
        timed = [i for i, ln in enumerate(lines) if (at := _at_ms(ln)) is not None and at >= since_ms]
        keep.update(timed[-SINCE_MAX:])
    out = []
    for i in sorted(keep):
        with contextlib.suppress(Exception):
            out.append(json.loads(lines[i]))
    return out


def latest_progress() -> dict[str, Any]:
    """Latest reported step per (slug, key), for the 3D factory to place workers."""
    f = paths.progress_file()
    if not f.exists():
        return {}
    out = {}
    for ln in f.read_text().splitlines():
        try:
            r = json.loads(ln)
            out[f"{r['slug']}::{r.get('key', '')}"] = r
        except Exception:
            pass
    return out


def read_log(slug: str, key: str = "") -> dict[str, Any]:
    """The newest run's block of the log, and whether it is still going."""
    slug = clean_slug(slug)
    text, running = runner.latest_run(slug, key)
    if not text.strip() and not key:  # nothing logged yet: show the latest report
        md = sorted(paths.logs_dir().glob(f"{slug}-*.md"))
        if md:
            text = md[-1].read_text(errors="replace")
    if len(text) > LOG_CAP:  # keep the run's first line: the page finds the run by it
        head = text.split("\n", 1)[0]
        text = f"{head}\n… ({len(text) - LOG_CAP} earlier characters cut) …\n{text[-LOG_CAP:]}"
    return {"slug": slug, "log": text or "(no output yet)", "running": running}
