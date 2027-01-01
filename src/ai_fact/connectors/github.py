"""Read-only GitHub / Git connector (ships with ai-fact — portable, no deps).

Passes through to `gh` or `git` but ONLY for read verbs. Refuses anything that writes
(push, commit, pr create/merge, issue create, delete, etc.). Auth is `gh auth login`
and your local clones — not this app.

  ai-fact connector github gh pr list -R owner/repo --state open
  ai-fact connector github gh pr view 123 -R owner/repo
  ai-fact connector github git -C /path/to/repo log --oneline -20

Setup: `brew install gh` then `gh auth login`; clone any repos you want to read.
"""

import os
import re
import subprocess
import sys
from collections.abc import Sequence
from urllib.parse import urlsplit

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
JQ_ENV = re.compile(r"ENV|(?<![\w$.])env\b")  # jq's $ENV and env print the whole environment, tokens and all
GIT_OK = {"log", "show", "diff", "status", "ls-files", "rev-parse", "blame", "shortlog", "describe", "cat-file", "grep"}
# not config / branch / tag / remote: they can write, and a config value can make git run a command
# From the git help of each verb above: these write a file, run a command (a pager, gpg, a diff or filter helper) or
# print a file from outside the repo. Abbreviations count too: grep, blame and cat-file take any unambiguous one.
GIT_BAD = (
    *("--output", "--open-files-in-pager", "--ext-diff", "--textconv", "--filters", "--show-signature"),
    *("--no-index", "--contents", "--ignore-revs-file"),
)
# describe --dirty and --broken write the index; status -v shows a diff through the repo's textconv
GIT_BAD_FOR = {"describe": ("--dirty", "--broken"), "status": ("--verbose",)}
# Short options refused anywhere in a bundle: -O is grep's pager and diff's order file, blame -S and grep -f read a
# file (an error prints its first line), status -v as above.
GIT_SHORT_BAD = {"blame": "OS", "grep": "Of", "status": "Ov"}
# Real options that share a prefix with one of those and do none of it. Not in cat-file: there --text is --textconv.
GIT_REAL = {
    "--text",
    "--output-indicator-new",
    "--output-indicator-old",
    "--output-indicator-context",
    "--output-object-format",
    "--ignore-rev",
}
GPG_FORMAT = re.compile(r"%[-+ ]?G")  # a --format placeholder such as %G? or %+GG: git runs gpg to check the signature
# A repo's own config can run a command on a read (fsmonitor, a hook, a gpg program, a pager): these turn each off,
# keep status from writing the index, and refuse an embedded bare repo and a grep outside any repo. A filter driver
# has no switch: git(1) SECURITY says not to run git at all in a .git directory that came from someone else.
GIT_CONFIG = (
    "core.fsmonitor=false",
    "core.hooksPath=/dev/null",
    "safe.bareRepository=explicit",
    "grep.fallbackToNoIndex=false",
    "gpg.program=gpg",
    "gpg.ssh.program=ssh-keygen",
    "gpg.x509.program=gpgsm",
)
GIT_SAFE = ["--no-pager", "--no-optional-locks", *(x for kv in GIT_CONFIG for x in ("-c", kv))]
# No lazy fetch of a missing object: it runs the repo's own transport settings. Not --no-lazy-fetch: a git too old
# to know it refuses the whole command, where it ignores an environment variable it does not know.
GIT_ENV = {"GIT_NO_LAZY_FETCH": "1"}
# After the verb: no external diff, textconv driver or blame.ignoreRevsFile (whose error quotes any file's first
# line) from the repo's config. --no-index mode refuses --topo-order, and diff falls into that mode by itself for a
# path outside the repo or outside any repo: it then exits instead of printing that file.
GIT_VERB_SAFE = {
    "diff": ("--topo-order", "--no-ext-diff", "--no-textconv"),
    "log": ("--no-textconv",),
    "show": ("--no-textconv",),
    "blame": ("--no-textconv", "--no-ignore-revs-file"),
}


def flag_values(a: Sequence[str], long: str, short: str) -> list[str]:
    """Each value gh's flag parser could read for --long or -short: --long v, --long=v, -s v, -sv, -s=v, -xs v."""
    out = []
    for i, x in enumerate(a):
        after = a[i + 1] if i + 1 < len(a) else ""
        if x == long:
            out.append(after)
        elif x.startswith(f"{long}="):
            out.append(x[len(long) + 1 :])
        elif x.startswith("-") and not x.startswith("--") and short in x[1:]:
            out.append(x[x.index(short, 1) + 1 :].removeprefix("=") or after)
    return out


def named_host(x: str) -> str | None:
    """The host a repo or URL argument names, as gh reads [HOST/]OWNER/REPO, a URL or git@host:path; None for none."""
    if "://" in x:
        return urlsplit(x).hostname or ""
    if x.startswith("git@"):
        return x[4:].split(":", 1)[0].lower()
    parts = x.split("/")
    return parts[0].lower() if len(parts) > 2 else None


def gh_allowed(a: Sequence[str]) -> bool:
    if not a or ((a[0], a[1] if len(a) > 1 else None) not in GH_OK and (a[0], None) not in GH_OK):
        return False
    if any(JQ_ENV.search(v) for v in flag_values(a, "--jq", "q")):
        return False
    if a[0] == "search":
        return True  # there --repo is a filter on the results (gh search prs --help), not a host to send a token to
    # gh sends GH_ENTERPRISE_TOKEN to a host that is not github.com, and GH_TOKEN to any *.ghe.com (gh help environment)
    hosts = {"github.com", (os.environ.get("GH_HOST") or "github.com").lower()}
    named = [x for x in a if "://" in x or x.startswith("git@")] + flag_values(a, "--repo", "R")
    if tuple(a[:2]) == ("repo", "view"):
        named += [x for x in a[2:] if not x.startswith("-")]
    return all((host := named_host(x)) is None or host in hosts for x in named)


def git_verb_at(a: Sequence[str]) -> int:
    i = 0
    while i + 1 < len(a) and a[i] == "-C":
        i += 2  # skip `-C <dir>`. Any other option before the verb is refused: `-c key=val` can run a command
    return i


def git_verb(a: Sequence[str]) -> str | None:
    i = git_verb_at(a)
    return a[i] if i < len(a) else None


def git_arg_ok(x: str, verb: str | None) -> bool:
    if GPG_FORMAT.search(x):
        return False
    if x == "--" or not x.startswith("-"):
        return True
    if not x.startswith("--"):
        return not set(x[1:]) & set(GIT_SHORT_BAD.get(verb or "", "O"))  # -iOcmd: -O takes the rest and runs it
    name = x.split("=", 1)[0]
    if name in GIT_REAL and verb != "cat-file":
        return True
    bad = GIT_BAD + GIT_BAD_FOR.get(verb or "", ())
    return not any(b.startswith(name) or name.startswith(b) for b in bad)  # --open is --open-files-in-pager


def git_ok(a: Sequence[str]) -> bool:
    verb = git_verb(a)
    return verb in GIT_OK and all(git_arg_ok(x, verb) for x in a)


def git_argv(a: Sequence[str]) -> list[str]:
    """git's command for a read git_ok passed: the switches above, the caller's -C dirs, the verb and its own."""
    i = git_verb_at(a)
    return ["git", *GIT_SAFE, *a[:i], a[i], *GIT_VERB_SAFE.get(a[i], ()), *a[i + 1 :]]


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
        assert not git_ok(["grep", "-iOcat", "x"]) and not git_ok(["grep", "--open=cat", "x"])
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
    cmd, env = (git_argv(rest), {**os.environ, **GIT_ENV}) if tool == "git" else ([tool, *rest], None)
    try:
        sys.exit(subprocess.run(cmd, env=env).returncode)
    except FileNotFoundError:
        sys.exit(f"{tool} not found — install it (see this file's header).")
