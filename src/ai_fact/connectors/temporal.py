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

# Whole command paths, each a leaf that takes only flags (`temporal <path> --help`): a write can sit one level
# below a read-looking group, as `operator cluster remove` and `upsert` do.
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
    ("operator", "cluster", "describe"),
    ("operator", "cluster", "health"),
    ("operator", "cluster", "list"),
    ("operator", "cluster", "system"),
    ("env", "list"),  # not env get: it prints the stored API key
}
# Options that send the configured API key or the payloads to another server, turn TLS off, or read another config
# or a local file (`temporal options`, `temporal workflow query --help`). The CLI takes no abbreviation of them.
BAD = {"--address", "--api-key", "--client-authority", "--codec-auth", "--codec-endpoint", "--codec-header"}
BAD |= {"--grpc-meta", "--config-file", "--env-file", "--profile", "--input-file"}


def flag_ok(arg: str) -> bool:
    name = arg.split("=", 1)[0]
    return name not in BAD and not name.startswith("--tls")


def allowed(args: Sequence[str]) -> bool:
    return any(tuple(args[: len(path)]) == path for path in OK) and all(flag_ok(a) for a in args)


def main(argv: list[str] | None = None) -> None:
    a = sys.argv[1:] if argv is None else argv
    if a[:1] == ["--selfcheck"]:
        assert allowed(["workflow", "list"])
        assert allowed(["schedule", "describe", "--schedule-id", "s"])
        assert not allowed(["workflow", "terminate", "--workflow-id", "w"])
        assert not allowed(["schedule", "delete"])
        assert not allowed(["env"])
        assert not allowed(["operator", "cluster", "remove"]) and not allowed(["operator", "cluster"])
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
