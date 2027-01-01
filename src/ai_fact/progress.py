"""Agents call this to report which workflow step they're on, so the 3D factory can
show the worker moving down the belt live.

  ai-fact progress <workflow-slug> <ticket-key> <step-number> [who] [status]

Appends one line to ~/.ai-fact/runs/progress.jsonl. The server serves the latest per
(slug, key) at GET /api/progress. If an agent never calls it, the factory just
falls back to the task's queued/running/done status — nothing breaks.
"""

import datetime
import json
import sys

from ai_fact import paths


def main(argv: list[str] | None = None) -> None:
    a = sys.argv[1:] if argv is None else argv
    if len(a) < 3:
        print("usage: ai-fact progress <slug> <key> <step> [who] [status]", file=sys.stderr)
        sys.exit(2)
    step: int | str = int(a[2]) if a[2].lstrip("-").isdigit() else a[2]
    rec = {
        "slug": a[0],
        "key": a[1],
        "step": step,
        "who": a[3] if len(a) > 3 else "",
        "status": a[4] if len(a) > 4 else "running",
        "at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    f = paths.progress_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a") as fh:
        fh.write(json.dumps(rec) + "\n")
    print(json.dumps(rec))
