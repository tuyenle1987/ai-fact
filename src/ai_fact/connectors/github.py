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
# From the git help of each verb above: these write a file, run a command (a pager, gpg, a diff or filter helper, the
# man viewer `git help` starts for `<verb> --help`, core.alternateRefsCommand), print a file from outside the repo, or
# open each submodule's repo (--recurse-submodules). Abbreviations count too: grep, blame and cat-file take any
# unambiguous one.
GIT_BAD = (
    *("--output", "--open-files-in-pager", "--ext-diff", "--textconv", "--filters", "--show-signature"),
    *("--no-index", "--contents", "--ignore-revs-file", "--help", "--alternate-refs", "--recurse-submodules"),
)
# describe --dirty and --broken write the index; status -v shows a diff through the repo's textconv, and its
# --no-ignore-submodules drops the pin below that keeps git status out of each submodule
GIT_BAD_FOR = {"describe": ("--dirty", "--broken"), "status": ("--verbose", "--no-ignore-submodules")}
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
# A repo's own config can name a command for a read to run. -c beats every config file and reaches each git that git
# starts: these turn off fsmonitor, the hooks dir, signature checks and the gpg programs, refuse an embedded bare repo
# and a grep outside any repo, start no git in a submodule (an inline diff, the status summary), which would read its
# own config without the switches after the verb, and keep grep out of submodules. --no-optional-locks: status writes
# no index.
GIT_CONFIG = (
    "core.fsmonitor=false",
    "core.hooksPath=/dev/null",
    "safe.bareRepository=explicit",
    "grep.fallbackToNoIndex=false",
    "gpg.program=gpg",
    "gpg.ssh.program=ssh-keygen",
    "gpg.x509.program=gpgsm",
    "log.showSignature=false",
    "diff.submodule=short",
    "status.submoduleSummary=false",
    "submodule.recurse=false",
)
GIT_SAFE = ["--no-pager", "--no-optional-locks", *(x for kv in GIT_CONFIG for x in ("-c", kv))]
# No switch above turns off a filter or merge driver the repo's config names, a hook (git diff writes the index, which
# runs post-index-change), core.alternateRefsCommand, or a log format with %G (gpg). -c does not beat core.worktree, and
# a pin of core.attributesFile or mailmap.file would drop the user's own: each points a read outside the repo. So
# git_refusal refuses a repo whose own config (local and worktree scope, with their includes) sets any of it.
REPO_COMMAND = re.compile(
    r"filter\..*\.(clean|smudge|process)|merge\..*\.driver|hook\..*\.command|core\.alternaterefscommand"
)
REPO_FORMAT = re.compile(r"pretty\..*|format\.pretty")  # git config --list prints each section and key lowercased
# Values that undo a pin: an inline diff runs git diff inside the submodule, log (what a bare --submodule means) reads
# its repo in-process, none and untracked bring back the dirty check, which runs git status inside each one
GIT_BAD_VALUE = {"--submodule": ("", "log", "diff"), "--ignore-submodules": ("none", "untracked")}
# No lazy fetch of a missing object: it runs the repo's own transport settings. Not --no-lazy-fetch: a git too old
# to know it refuses the whole command, where it ignores an environment variable it does not know.
GIT_ENV = {"GIT_NO_LAZY_FETCH": "1"}
# After the verb: no external diff, textconv driver or blame.ignoreRevsFile (whose error quotes any file's first
# line) from the repo's config, and no dirty check in a submodule. --no-index mode refuses --topo-order, and diff
# falls into that mode by itself for a path outside the repo or outside any repo: it then exits instead of printing
# that file.
GIT_VERB_SAFE = {
    "diff": ("--topo-order", "--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty"),
    "log": ("--no-textconv",),
    "show": ("--no-textconv",),
    "blame": ("--no-textconv", "--no-ignore-revs-file"),
    "status": ("--ignore-submodules=dirty",),
}
# Files git reads in a git dir show in its errors and status (a bad graft, shallow, packed-refs or multi-pack-index
# chain line, each line of alternates, the bisect and rebase state), so a symlink there prints a file from outside.
# Skipped, and each may be a symlink: loose objects (git inflates one and prints no line of it), hooks (pinned to
# /dev/null above), lfs (git never reads it) and modules, whose submodule git dirs are walked when a read opens one.
GIT_DIR_SKIP = re.compile(r"objects/[0-9a-f]{2}|hooks|lfs|modules")
OBJECTS_SKIP = re.compile(r"[0-9a-f]{2}")  # the same, in an object dir an alternates file names
# Reads of worktree files, and of each checked-out submodule's refs (status, diff and ls-files -m compare its HEAD
# with the gitlink)
WORKTREE_VERBS = {"diff", "status", "ls-files", "grep", "blame"}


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
    name, _, value = x.partition("=")
    if name in GIT_REAL and verb != "cat-file":
        return True
    if any(opt.startswith(name) and value in values for opt, values in GIT_BAD_VALUE.items()):
        return False
    bad = GIT_BAD + GIT_BAD_FOR.get(verb or "", ())
    return not any(b.startswith(name) or name.startswith(b) for b in bad)  # --open is --open-files-in-pager


def git_ok(a: Sequence[str]) -> bool:
    verb = git_verb(a)
    return verb in GIT_OK and all(git_arg_ok(x, verb) for x in a)


def git_argv(a: Sequence[str]) -> list[str]:
    """git's command for a read git_ok passed: the switches above, the caller's -C dirs, the verb and its own."""
    i = git_verb_at(a)
    return ["git", *GIT_SAFE, *a[:i], a[i], *GIT_VERB_SAFE.get(a[i], ()), *a[i + 1 :]]


def git_look(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """git with the pins above, its output kept: the gate's own look at a repo before the read."""
    return subprocess.run(
        ["git", *GIT_SAFE, *args],
        capture_output=True,
        text=True,
        errors="surrogateescape",
        stdin=subprocess.DEVNULL,
        env={**os.environ, **GIT_ENV},
    )


def worktree_is_its_checkout(dirs: Sequence[str]) -> bool:
    """A core.worktree naming the checkout that holds this repo's .git, as a submodule's git dir does."""
    here = git_look([*dirs, "rev-parse", "--absolute-git-dir", "--show-toplevel"])
    *paths, rest = here.stdout.split("\n")
    if here.returncode or rest or len(paths) != 2:  # one path a line, as in git_refusal
        return False
    back = git_look(["-C", paths[1], "rev-parse", "--absolute-git-dir"])
    return not back.returncode and back.stdout == f"{paths[0]}\n"


def read_text(path: str) -> str:
    """A file git reads as text, or "" when it cannot be read."""
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as f:
            return f.read()
    except OSError:
        return ""


def cd(dirs: Sequence[str]) -> str | None:
    """The real dir git's -C options move to from here; None when one is not a dir."""
    here = os.getcwd()
    for d in dirs[1::2]:
        here = os.path.realpath(os.path.join(here, d))
        if not os.path.isdir(here):
            return None
    return here


def is_git_dir(d: str) -> bool:
    """A dir git would take for a git dir: a HEAD, and objects and refs dirs or a commondir file naming where they
    are (git also reads what HEAD holds)."""
    return os.path.lexists(os.path.join(d, "HEAD")) and (
        os.path.isfile(os.path.join(d, "commondir"))
        or all(os.path.isdir(os.path.join(d, x)) for x in ("objects", "refs"))
    )


def dot_git(d: str) -> str | None:
    """The git dir d/.git is, or names as a gitfile (`gitdir: <path>`, from d); None for neither."""
    dot = os.path.join(d, ".git")
    if os.path.isfile(dot):
        text = read_text(dot)
        return os.path.realpath(os.path.join(d, text[8:].rstrip("\r\n"))) if text.startswith("gitdir: ") else None
    return os.path.realpath(dot) if is_git_dir(dot) else None


def found_git_dir(cwd: str) -> str | None:
    """The git dir git finds from cwd: in the nearest dir, cwd or above, that holds a .git or is a git dir."""
    d = cwd
    while not (found := dot_git(d) or (d if is_git_dir(d) else None)) and d != os.path.dirname(d):
        d = os.path.dirname(d)
    return found


def common_dir(git_dir: str) -> str:
    """The dir git_dir/commondir names (a linked worktree's main git dir), or git_dir itself."""
    return os.path.realpath(os.path.join(git_dir, read_text(os.path.join(git_dir, "commondir")).rstrip("\r\n")))


def symlink_under(root: str, skip: re.Pattern[str]) -> str | None:
    """Why a read under root could leave it: a symlink, or a dir the gate cannot list, which could hide one (git opens
    a file in it by name). A path from root that skip matches is neither walked nor counted."""
    todo = [""]
    while todo:
        here = os.path.normpath(os.path.join(root, todo.pop()))
        try:
            entries = list(os.scandir(here))
        except (FileNotFoundError, NotADirectoryError):  # nothing there for git to read either
            continue
        except OSError:
            return f"refused: the gate cannot list {here}, which could hide a symlink from it"
        for e in entries:
            path = os.path.relpath(e.path, root)
            if skip.fullmatch(path):
                continue
            if e.is_symlink():
                return (
                    f"refused: git would read through {e.path}, a symlink, which can point it at a file outside"
                    " the repo"
                )
            if e.is_dir(follow_symlinks=False):
                todo.append(path)
    return None


def repo_link(git_dir: str) -> str | None:
    """Why a repo may not be read: a symlink in its git dir, its common dir, or an object dir its alternates name (and
    theirs, as far as they chain), each walked before it is read; None when there is none."""
    if why := symlink_under(git_dir, GIT_DIR_SKIP):
        return why
    common = common_dir(git_dir)
    if common != git_dir and (why := symlink_under(common, GIT_DIR_SKIP)):
        return why
    todo, seen = [os.path.join(common, "objects")], set()
    while todo:
        objects = todo.pop()
        for line in read_text(os.path.join(objects, "info", "alternates")).split("\n"):
            if line.startswith('"'):  # git unquotes it, C-style
                return "refused: this repo's alternates name an object dir in quotes, which the gate does not read"
            alt = os.path.realpath(os.path.join(objects, line))  # a relative one is from the dir that names it
            if line and not line.startswith("#") and alt not in seen:
                if why := symlink_under(alt, OBJECTS_SKIP):
                    return why
                seen.add(alt)
                todo.append(alt)
    return None


def inside(path: str, top: str) -> bool:
    return os.path.commonpath([os.path.realpath(path), top]) == top


def worktree_refusal(cwd: str, top: str, verb: str, args: Sequence[str]) -> str | None:
    """Why a read of top's worktree could open a file outside it: an index entry that leaves it or sits under a
    symlinked dir, a checked-out submodule whose git dir repo_link refuses, or a blame path in a dir outside it."""
    listed = git_look(["-C", top, "ls-files", "-z", "--stage"])  # mode object stage TAB path, each ended by NUL
    if listed.returncode:
        return "refused: git could not list this repo's index"
    dirs: set[str] = set()
    gitlinks = []
    for entry in filter(None, listed.stdout.split("\0")):
        meta, _, path = entry.partition("\t")
        if path.startswith("/") or {"", ".", ".."} & set(path.split("/")):
            return (
                "refused: this repo's index names a path git would not write (absolute, or with an empty, . or .. part)"
            )
        if meta.startswith("160000 "):
            gitlinks.append(path)
        d = os.path.dirname(path)
        while d and d not in dirs:
            dirs.add(d)
            d = os.path.dirname(d)
    if link := next((d for d in sorted(dirs) if os.path.islink(os.path.join(top, d))), None):
        return f"refused: {link} in this repo's worktree is a symlink, so a read of a file under it leaves the repo"
    for path in gitlinks:  # past the dir check; a gitlink that is a symlink git opens no repo through either
        here = os.path.join(top, path)
        if not os.path.islink(here) and (sub := dot_git(here)) and (why := repo_link(sub)):
            return why
    if verb == "blame":  # its path may be in HEAD only; any argument may be it
        end = args.index("--") if "--" in args else len(args)
        base = cwd if inside(cwd, top) else top  # run from outside the worktree (its git dir), git reads from the top
        ranges = {j + 1 for j, y in enumerate(args[:end]) if y == "-L"}  # -L /re/ is a range, not a path in /
        for x in [
            *(y for j, y in enumerate(args[:end]) if not y.startswith("-") and j not in ranges),
            *args[end + 1 :],
        ]:
            d = os.path.dirname(os.path.normpath(os.path.join(base, x)))
            if os.path.isdir(d) and not inside(d, top):
                return f"refused: blame would read {x} from a dir outside the worktree"
    return None


def git_refusal(a: Sequence[str]) -> str | None:
    """Why the repo a read names may not be read; None when it may. The files under its git dir are checked before
    any git runs, and each message is the gate's own: an error of git's can quote a line of the file it read."""
    i = git_verb_at(a)
    dirs = a[:i]
    cwd = cd(dirs)
    if cwd is None:
        return "refused: git could not change to a -C dir"
    git_dir = found_git_dir(cwd)
    if git_dir is None:
        return "refused: not in a git repo (this dir or any above it)"
    if why := repo_link(git_dir):
        return why
    here = git_look([*dirs, "rev-parse", "--absolute-git-dir", "--git-common-dir", "--show-toplevel"])
    *paths, rest = here.stdout.split("\n")
    want = 2 if here.returncode else 3  # no top line when there is no worktree: rev-parse then fails
    if len(paths) > want:  # git prints one path a line, so a line more is a path that holds a line break
        return "refused: a path of this repo holds a line break, and git prints each path as one line"
    found, common, top = [*paths, "", "", ""][:3]
    if (
        rest
        or len(paths) < want
        or not found
        or os.path.realpath(found) != git_dir
        or os.path.realpath(os.path.join(cwd, common)) != common_dir(git_dir)
    ):
        return "refused: git did not find the git dir the gate checked"
    listed = git_look([*dirs, "config", "--list", "--show-scope", "-z"])  # scope NUL key LF value NUL, each entry
    if listed.returncode:  # a config git cannot parse, or a git too old for --show-scope
        return "refused: git could not read this repo's config"
    items = listed.stdout.split("\0")
    for scope, entry in zip(items[::2], items[1::2], strict=False):
        key, _, value = entry.partition("\n")
        if scope not in ("local", "worktree"):  # the global and system config are the user's, a git-lfs filter too
            continue
        if REPO_COMMAND.fullmatch(key) or (REPO_FORMAT.fullmatch(key) and GPG_FORMAT.search(value)):
            return f"refused: this repo's own config sets {key}, a command git would run on a read"
        if key in ("core.attributesfile", "mailmap.file"):  # git prints from it: a bad attribute name, a mailmap name
            return f"refused: this repo's own config sets {key}, which can point git at a file outside the repo"
        if key == "core.worktree" and not worktree_is_its_checkout(dirs):
            return "refused: this repo's own config sets core.worktree, which points git at files outside the repo"
    if top and os.path.islink(os.path.join(top, ".gitmodules")):  # log -p and show read it through the link
        return "refused: this repo's .gitmodules is a symlink, which git reads through to the file it points at"
    return worktree_refusal(cwd, top, a[i], a[i + 1 :]) if top and a[i] in WORKTREE_VERBS else None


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
    # git reads what the gate's looks read when a config includes /dev/stdin or /dev/fd/N: stdin from /dev/null and no
    # other fd of the caller's. Its stdout and stderr stay the caller's: an include of those makes the looks, whose own
    # are pipes, fail or wait, so no read starts.
    stdin = subprocess.DEVNULL if tool == "git" else None
    try:
        if tool == "git" and (why := git_refusal(rest)):
            sys.exit(why)
        sys.exit(subprocess.run(cmd, env=env, stdin=stdin, close_fds=True).returncode)
    except FileNotFoundError:
        sys.exit(f"{tool} not found — install it (see this file's header).")
