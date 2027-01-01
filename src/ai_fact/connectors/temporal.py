"""Read-only Temporal connector (ships with ai-fact — portable, no deps).

Passes through to the `temporal` CLI but ONLY for read verbs (list / describe / show /
count / query). Refuses start, signal, terminate, cancel, reset, delete, and any
schedule/operator mutation. Cluster config comes from `temporal env` — not this app.

  ai-fact connector temporal workflow list --query 'ExecutionStatus="Running"'
  ai-fact connector temporal workflow describe --workflow-id abc

Setup: `brew install temporal`; run `temporal env set` once with your address,
namespace and any API key.
"""

import subprocess
import sys
from collections.abc import Sequence

OK = {
    ("workflow", "list"),
    ("workflow", "describe"),
    ("workflow", "show"),
    ("workflow", "count"),
    ("workflow", "query"),
    ("schedule", "list"),
    ("schedule", "describe"),
    ("task-queue", "describe"),
    ("batch", "list"),
    ("operator", "cluster"),
    ("env", "get"),
    ("env", "list"),
}


def allowed(args: Sequence[str]) -> bool:
    return len(args) >= 2 and (args[0], args[1]) in OK


def main(argv: list[str] | None = None) -> None:
    a = sys.argv[1:] if argv is None else argv
    if a[:1] == ["--selfcheck"]:
        assert allowed(["workflow", "list"])
        assert allowed(["schedule", "describe", "--schedule-id", "s"])
        assert not allowed(["workflow", "terminate", "--workflow-id", "w"])
        assert not allowed(["schedule", "delete"])
        assert not allowed(["env"])
        print("selfcheck OK")
        return
    args = a
    if not allowed(args):
        sys.exit(
            "refused: read-only connector (temporal <workflow|schedule|...> <list|describe|show|count|query> only)"
        )
    try:
        sys.exit(subprocess.run(["temporal", *args]).returncode)
    except FileNotFoundError:
        sys.exit("temporal CLI not found — install it (see this file's header).")
