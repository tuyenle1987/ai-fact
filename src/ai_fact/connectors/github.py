"""Read-only GitHub / Git connector (ships with ai-fact — portable, no deps).

Passes through to `gh` or `git` but ONLY for read verbs. Refuses anything that writes
(push, commit, pr create/merge, issue create, delete, etc.). Auth is `gh auth login`
and your local clones — not this app.

  ai-fact connector github gh pr list -R owner/repo --state open
  ai-fact connector github gh pr view 123 -R owner/repo
  ai-fact connector github git -C /path/to/repo log --oneline -20

Setup: `brew install gh` then `gh auth login`; clone any repos you want to read.
"""

import subprocess
import sys
from collections.abc import Sequence

GH_OK = {
    ("pr", "list"),
    ("pr", "view"),
    ("pr", "diff"),
    ("pr", "checks"),
    ("pr", "status"),
    ("issue", "list"),
    ("issue", "view"),
    ("repo", "view"),
    ("release", "list"),
    ("release", "view"),
    ("run", "list"),
    ("run", "view"),
    ("search", None),
}
GIT_OK = {"log", "show", "diff", "status", "ls-files", "rev-parse", "blame", "shortlog", "describe", "cat-file", "grep"}
# not config / branch / tag / remote: they can write, and a config value can make git run a command
GIT_BAD = ("--output", "-O", "--open-files-in-pager", "--ext-diff", "--textconv")  # write a file or run a command


def gh_allowed(a: Sequence[str]) -> bool:
    if not a:
        return False
    return (a[0], a[1] if len(a) > 1 else None) in GH_OK or (a[0], None) in GH_OK


def git_verb(a: Sequence[str]) -> str | None:
    i = 0
    while i + 1 < len(a) and a[i] == "-C":
        i += 2  # skip `-C <dir>`. Any other option before the verb is refused: `-c key=val` can run a command
    return a[i] if i < len(a) else None


def git_ok(a: Sequence[str]) -> bool:
    return git_verb(a) in GIT_OK and not any(x.startswith(GIT_BAD) for x in a)


def main(argv: list[str] | None = None) -> None:
    a = sys.argv[1:] if argv is None else argv
    if a[:1] == ["--selfcheck"]:
        assert gh_allowed(["pr", "list"]) and gh_allowed(["search", "code", "x"])
        assert not gh_allowed(["pr", "create"]) and not gh_allowed(["pr", "merge"])
        assert git_verb(["-C", "/r", "log", "--oneline"]) == "log"
        assert git_verb(["push"]) == "push"  # recognised, and 'push' not in GIT_OK -> refused below
        assert "push" not in GIT_OK and "commit" not in GIT_OK
        assert git_ok(["-C", "/r", "log", "--oneline"]) and not git_ok(["-c", "core.fsmonitor=touch /tmp/x", "status"])
        assert not git_ok(["config", "core.fsmonitor", "x"]) and not git_ok(["log", "--output=/tmp/x"])
        assert not git_ok(["grep", "-Ocat", "x"]), "these write a file or run a command"
        print("selfcheck OK")
        return
    if not a:
        sys.exit(
            "usage: ai-fact connector github gh <read-verb> ...  |  ai-fact connector github git -C <dir> <read-verb> ..."
        )
    tool, rest = a[0], a[1:]
    if tool == "gh":
        ok = gh_allowed(rest)
    elif tool == "git":
        ok = git_ok(rest)
    else:
        sys.exit("refused: first arg must be 'gh' or 'git'")
    if not ok:
        sys.exit(
            "refused: read-only connector (gh pr/issue/repo/run/search view/list, or git log/show/diff/status/... only)"
        )
    try:
        sys.exit(subprocess.run([tool, *rest]).returncode)
    except FileNotFoundError:
        sys.exit(f"{tool} not found — install it (see this file's header).")
