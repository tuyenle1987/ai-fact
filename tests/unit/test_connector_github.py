"""The GitHub connector's read-only gate: the old `github.py --selfcheck` asserts, one test each, plus the command."""

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from ai_fact.connectors import github
from ai_fact.connectors.github import GIT_OK, gh_allowed, git_ok, git_verb


def test_gh_read_verbs_are_allowed() -> None:
    assert gh_allowed(["pr", "list"])
    assert gh_allowed(["search", "code", "x"])


def test_gh_write_verbs_are_refused() -> None:
    assert not gh_allowed(["pr", "create"])
    assert not gh_allowed(["pr", "merge"])


def test_git_verb_skips_dash_c_dir() -> None:
    assert git_verb(["-C", "/r", "log", "--oneline"]) == "log"


def test_git_verb_recognises_push() -> None:
    assert git_verb(["push"]) == "push"  # recognised, and 'push' not in GIT_OK -> refused below


def test_push_and_commit_are_not_read_verbs() -> None:
    assert "push" not in GIT_OK
    assert "commit" not in GIT_OK


def test_git_log_ok_but_dash_lowercase_c_config_refused() -> None:
    assert git_ok(["-C", "/r", "log", "--oneline"])
    assert not git_ok(["-c", "core.fsmonitor=touch /tmp/x", "status"])


def test_git_config_and_output_file_refused() -> None:
    assert not git_ok(["config", "core.fsmonitor", "x"])
    assert not git_ok(["log", "--output=/tmp/x"])


def test_git_grep_open_files_in_pager_refused() -> None:
    assert not git_ok(["grep", "-Ocat", "x"]), "these write a file or run a command"


def test_selfcheck_command_still_prints_ok(capsys: pytest.CaptureFixture[str]) -> None:
    github.main(["--selfcheck"])
    assert capsys.readouterr().out == "selfcheck OK\n"


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        ([], "usage: ai-fact connector github gh <read-verb> ..."),
        (["svn", "log"], "refused: first arg must be 'gh' or 'git'"),
        (["gh", "pr", "merge", "1"], "refused: read-only connector"),
        (["git", "push"], "refused: read-only connector"),
    ],
)
def test_refusals_exit_with_a_message(argv: list[str], message: str) -> None:
    with pytest.raises(SystemExit) as e:
        github.main(argv)
    assert str(e.value.code).startswith(message)


# ---------- every refusal ----------

GH_READS = [["pr", v] for v in ("list", "view", "diff", "checks", "status")]
GH_READS += [["issue", "list"], ["issue", "view"], ["repo", "view"], ["release", "list"], ["release", "view"]]
GH_READS += [["run", "list"], ["run", "view"], ["search", "prs", "is:open"], ["search"]]


@pytest.mark.parametrize("args", GH_READS)
def test_each_gh_read_verb_is_allowed(args: list[str]) -> None:
    assert gh_allowed([*args, "-R", "o/r"])


@pytest.mark.parametrize(
    "args",
    [
        *[["pr", v] for v in ("create", "merge", "close", "reopen", "edit", "comment", "review", "checkout", "ready")],
        *[["issue", v] for v in ("create", "close", "reopen", "edit", "comment", "delete", "transfer", "lock")],
        *[["repo", v] for v in ("create", "delete", "edit", "fork", "clone", "rename", "archive", "sync")],
        *[["release", v] for v in ("create", "delete", "edit", "upload", "download")],
        *[["run", v] for v in ("rerun", "cancel", "delete", "download")],
        ["api", "repos/o/r/pulls", "-X", "POST"],
        ["workflow", "run", "deploy"],
        ["secret", "set", "X"],
        ["auth", "logout"],
        ["--repo", "o/r", "pr", "list"],
        ["pr"],
        [],
    ],
)
def test_every_other_gh_command_is_refused(args: list[str]) -> None:
    assert not gh_allowed(args)


@pytest.mark.parametrize(
    "verb",
    ["log", "show", "diff", "status", "ls-files", "rev-parse", "blame", "shortlog", "describe", "cat-file", "grep"],
)
def test_each_git_read_verb_is_allowed(verb: str) -> None:
    assert git_ok(["-C", "/r", verb])
    assert git_ok([verb, "HEAD"])


@pytest.mark.parametrize(
    "args",
    [
        *[[v] for v in ("push", "commit", "config", "branch", "tag", "remote", "checkout", "switch", "reset")],
        *[[v] for v in ("restore", "clean", "fetch", "pull", "merge", "rebase", "stash", "gc", "apply", "am")],
        *[[v] for v in ("worktree", "submodule", "notes", "update-ref", "rm", "mv", "add", "init", "clone")],
        ["cherry-pick", "abc"],
        ["revert", "abc"],
        ["-C", "/r", "-C", "/s", "push"],
    ],
)
def test_every_other_git_verb_is_refused(args: list[str]) -> None:
    assert not git_ok(args)


@pytest.mark.parametrize(
    "args",
    [
        ["-c", "core.pager=touch /tmp/x", "log"],
        ["--git-dir=/r/.git", "log"],
        ["--exec-path=/tmp", "log"],
        ["-p", "log"],
        ["-C"],
        ["-C", "/r"],
        [],
    ],
)
def test_no_option_but_dash_c_dir_may_come_before_the_verb(args: list[str]) -> None:
    assert not git_ok(args)


def test_dash_c_dir_may_repeat() -> None:
    assert git_verb(["-C", "/r", "-C", "sub", "log"]) == "log"
    assert git_ok(["-C", "/r", "-C", "sub", "log"])


# spelled out, not read from GIT_BAD: a flag dropped from it must fail here
@pytest.mark.parametrize(
    "flag",
    ["--output", "-O", "--open-files-in-pager", "--ext-diff", "--textconv", "--filters", "--show-signature"],
)
@pytest.mark.parametrize("verb", ["log", "diff", "grep", "show", "blame", "shortlog", "cat-file"])
def test_each_flag_that_writes_a_file_or_runs_a_command_is_refused(flag: str, verb: str) -> None:
    assert not git_ok([verb, flag])
    assert not git_ok([verb, f"{flag}=x"])
    assert not git_ok(["-C", "/r", verb, "a", f"{flag}x"])


# Refused whether or not this git takes the spelling: git 2.54 takes abbreviations in grep and cat-file, not in log,
# show or diff, and another version or parser may.
@pytest.mark.parametrize(
    "args",
    [
        pytest.param(["grep", "-iOtouch /tmp/x", "x"], id="-O bundled after another short flag"),
        pytest.param(["grep", "--open=touch /tmp/x", "x"], id="--open-files-in-pager abbreviated"),
        pytest.param(["grep", "--op=touch /tmp/x", "x"], id="its shortest abbreviation"),
        pytest.param(["grep", "-nO", "x"], id="-O last in a bundle: the default pager"),
        pytest.param(["grep", "-3Otouch /tmp/x", "x"], id="-O after a context count"),
        pytest.param(["-C", "/r", "grep", "-e", "x", "-wIOtouch /tmp/x"], id="-O deep in a later bundle"),
        pytest.param(["grep", "--textc", "x"], id="grep: --textconv abbreviated"),
        pytest.param(["cat-file", "--text", "HEAD:a"], id="cat-file has no --text: it abbreviates --textconv"),
        pytest.param(["cat-file", "--t", "HEAD:a"], id="cat-file: --t abbreviates --textconv"),
        pytest.param(["cat-file", "--filters", "HEAD:a"], id="cat-file: runs the smudge filters"),
        pytest.param(["cat-file", "--filte", "HEAD:a"], id="cat-file: --filters abbreviated"),
        pytest.param(["cat-file", "--filter", "HEAD:a"], id="cat-file: --filters, in a git without --filter"),
        pytest.param(["log", "--show-signature"], id="log: runs gpg"),
        pytest.param(["show", "--show-sig", "HEAD"], id="show: --show-signature abbreviated"),
        pytest.param(["log", "--format=%G?"], id="a %G placeholder runs gpg"),
        pytest.param(["log", "--format=%+GG"], id="a %+G placeholder"),
        pytest.param(["log", "--pretty=format:% GS"], id="a % G placeholder in --pretty"),
        pytest.param(["shortlog", "--format=%-GK", "HEAD"], id="shortlog: a %-G placeholder"),
        pytest.param(["blame", "--output=/tmp/x", "a"], id="blame takes diff options: writes the file"),
        pytest.param(["shortlog", "--output=/tmp/x", "HEAD"], id="shortlog: writes the file"),
        pytest.param(["log", "--outp=/tmp/x"], id="--output abbreviated"),
        pytest.param(["diff", "--ext"], id="--ext-diff abbreviated"),
        pytest.param(["show", "--textco", "HEAD"], id="--textconv abbreviated"),
    ],
)
def test_another_spelling_of_a_flag_that_writes_or_runs_is_refused(args: list[str]) -> None:
    assert not git_ok(args)


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(["log", "-p", "--text"], id="--text is a real option, not --textconv"),
        pytest.param(["grep", "--text", "x"], id="grep's --text"),
        pytest.param(["blame", "--text", "a"], id="blame's --text, a diff option"),
        pytest.param(["diff", "--output-indicator-new=>", "--output-indicator-old=<"], id="--output-indicator-*"),
        pytest.param(["show", "--output-indicator-context=."], id="--output-indicator-context"),
        pytest.param(["rev-parse", "--output-object-format=sha1", "HEAD"], id="rev-parse --output-object-format"),
        pytest.param(["log", "-p", "--no-textconv", "--no-ext-diff"], id="the --no- forms turn them off"),
        pytest.param(["grep", "--no-open-files-in-pager", "x"], id="--no-open-files-in-pager"),
        pytest.param(["grep", "--ext-grep", "--extended-regexp", "-e", "a|b"], id="--ext-grep is ignored by git"),
        pytest.param(["ls-files", "--others", "--exclude-standard"], id="ls-files"),
        pytest.param(["log", "--oneline", "--topo-order", "--show-notes", "--", "src/a.py"], id="log, -- and a path"),
        pytest.param(["log", "--format=%H %an %s", "-S", "TODO"], id="a format with no %G, a -S value of its own"),
    ],
)
def test_a_real_option_that_only_shares_a_prefix_is_allowed(args: list[str]) -> None:
    assert git_ok(args)


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(["grep", "--help"], id="git turns <verb> --help into git help, which runs the repo's man.viewer"),
        *[pytest.param([verb, "--help"], id=verb) for verb in ("ls-files", "rev-parse", "shortlog", "cat-file")],
        pytest.param(["-C", "/r", "describe", "--help"], id="after -C"),
        pytest.param(["grep", "--hel", "-e", "x"], id="--help abbreviated"),
        pytest.param(["log", "--help-all"], id="a longer spelling"),
        pytest.param(["log", "--alternate-refs", "--oneline"], id="--alternate-refs runs core.alternateRefsCommand"),
        pytest.param(["shortlog", "-s", "--alternate-refs", "HEAD"], id="shortlog --alternate-refs"),
        pytest.param(["blame", "--alternate-refs", "a"], id="blame --alternate-refs"),
        pytest.param(["show", "-s", "--alternate", "HEAD"], id="--alternate-refs abbreviated"),
    ],
)
def test_help_and_alternate_refs_are_refused(args: list[str]) -> None:
    assert not git_ok(args)


@pytest.mark.parametrize(
    "args",
    [
        ["grep", "--heading", "-e", "x"],
        ["grep", "-h", "-e", "x"],  # -h: no file names
        ["log", "-p", "--histogram"],
        ["log", "--all", "--author=x", "--after=2020-01-01"],
        ["grep", "--recursive", "-e", "x"],
        ["grep", "--no-recurse-submodules", "-e", "x"],
    ],
)
def test_the_options_near_help_alternate_refs_and_recurse_submodules_are_allowed(args: list[str]) -> None:
    assert git_ok(args)


def test_a_bundle_holding_an_uppercase_o_is_refused_even_as_a_stuck_value() -> None:
    assert not git_ok(["log", "-STODO"])  # the gate does not parse values out of a bundle
    assert git_ok(["log", "-S", "TODO"])  # the same search, with its value as its own argument


# Each prints a file from outside the repo (an error message quotes its first line), or writes the index.
@pytest.mark.parametrize(
    "args",
    [
        pytest.param(["diff", "--no-index", "/etc/passwd", "/dev/null"], id="diff --no-index"),
        pytest.param(["-C", "/r", "diff", "--no-ind", "/etc/passwd", "/dev/null"], id="diff: --no-index abbreviated"),
        pytest.param(["-C", "/tmp", "grep", "--no-index", "-e", "key"], id="grep --no-index"),
        pytest.param(["grep", "--no-i", "-e", "key"], id="grep: --no-index abbreviated"),
        pytest.param(["blame", "--contents", "/etc/passwd", "--", "a"], id="blame --contents"),
        pytest.param(["blame", "--cont=/etc/passwd", "a"], id="blame: --contents abbreviated"),
        pytest.param(["blame", "-S", "/etc/passwd", "a"], id="blame -S: a revs file"),
        pytest.param(["blame", "-wS/etc/passwd", "a"], id="blame: -S in a bundle"),
        pytest.param(["blame", "--ignore-revs-file", "/etc/passwd", "a"], id="blame --ignore-revs-file"),
        pytest.param(["blame", "--ignore-revs-file=/etc/passwd", "a"], id="blame --ignore-revs-file="),
        pytest.param(["blame", "--ignore-revs", "/etc/passwd", "a"], id="blame: --ignore-revs-file abbreviated"),
        pytest.param(["grep", "-f", "/etc/passwd"], id="grep -f: a patterns file"),
        pytest.param(["grep", "-E", "-f/etc/passwd"], id="grep: -f with its value stuck"),
        pytest.param(["grep", "-Ef", "/etc/passwd"], id="grep: -f in a bundle"),
        pytest.param(["describe", "--dirty"], id="describe --dirty writes the index"),
        pytest.param(["describe", "--dirty=-x"], id="describe --dirty="),
        pytest.param(["describe", "--dir"], id="describe: --dirty abbreviated"),
        pytest.param(["describe", "--broken"], id="describe --broken writes the index"),
        pytest.param(["status", "-v"], id="status -v: a diff through the repo's textconv"),
        pytest.param(["status", "-vv"], id="status -vv"),
        pytest.param(["status", "-sv"], id="status: -v in a bundle"),
        pytest.param(["status", "--verbose"], id="status --verbose"),
        pytest.param(["status", "--verb"], id="status: --verbose abbreviated"),
    ],
)
def test_a_read_of_a_file_outside_the_repo_or_a_write_to_the_index_is_refused(args: list[str]) -> None:
    assert not git_ok(args)


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(["blame", "--ignore-rev", "abc", "a"], id="--ignore-rev is not --ignore-revs-file"),
        pytest.param(["blame", "--no-ignore-revs-file", "a"], id="blame --no-ignore-revs-file"),
        pytest.param(["grep", "--context=3", "--count", "-e", "x"], id="--context and --count are not --contents"),
        pytest.param(["diff", "--cached", "--stat", "--no-indent-heuristic"], id="diff options near --no-index"),
        pytest.param(["log", "--cc", "-p"], id="log --cc"),
        pytest.param(["grep", "-F", "-n", "-i", "-e", "x"], id="grep -F is not -f"),
        pytest.param(["describe", "--tags", "--always"], id="describe"),
        pytest.param(["status", "-sb", "-uno", "--porcelain=v2"], id="status"),
        pytest.param(["blame", "-w", "-M", "-C", "a"], id="blame -w -M -C"),
    ],
)
def test_the_reads_near_those_are_still_allowed(args: list[str]) -> None:
    assert git_ok(args)


@pytest.mark.parametrize(
    ("args", "argv"),
    [  # after the verb: the repo's external diff, textconv and ignore-revs file off, and no dirty check in a submodule
        (
            ["diff", "HEAD"],
            ["diff", "--topo-order", "--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty", "HEAD"],
        ),
        (
            ["-C", "/r", "-C", "s", "blame", "a"],
            ["-C", "/r", "-C", "s", "blame", "--no-textconv", "--no-ignore-revs-file", "a"],
        ),
        (["log", "-p"], ["log", "--no-textconv", "-p"]),
        (["show", "HEAD"], ["show", "--no-textconv", "HEAD"]),
        (["status"], ["status", "--ignore-submodules=dirty"]),
        (["grep", "-e", "x"], ["grep", "-e", "x"]),
    ],
)
def test_git_runs_with_the_repos_own_commands_turned_off(args: list[str], argv: list[str]) -> None:
    assert github.git_argv(args) == ["git", *GIT_SAFE, *argv]


GH_HOST_REFUSED = [
    ["pr", "list", "-R", "evil.example/o/r"],
    ["pr", "list", "--repo", "evil.example/o/r"],
    ["pr", "list", "--repo=evil.example/o/r"],
    ["pr", "list", "-Revil.example/o/r"],
    ["pr", "list", "-R=evil.example/o/r"],
    ["pr", "list", "-wR", "evil.example/o/r"],
    ["pr", "list", "-R", "EVIL.example/o/r"],
    ["pr", "list", "-R", "evil.ghe.com/o/r"],  # GH_TOKEN goes to any *.ghe.com
    ["issue", "view", "https://evil.example/o/r/issues/1"],
    ["pr", "diff", "http://evil.example/o/r/pull/1"],
    ["pr", "view", "ssh://git@evil.example/o/r"],
    ["pr", "view", "git@evil.example:o/r"],
    ["pr", "view", "https:///o/r/pull/1"],
    ["repo", "view", "evil.example/o/r"],
    ["repo", "view", "https://evil.example/o/r"],
    ["release", "view", "v1", "-R", "evil.example/o/r"],
]


@pytest.mark.parametrize("args", GH_HOST_REFUSED)
def test_gh_refuses_a_repo_or_url_on_another_host_which_gh_would_send_a_token(args: list[str]) -> None:
    assert not gh_allowed(args)


@pytest.mark.parametrize(
    "args",
    [
        ["pr", "list", "-R", "o/r"],
        ["pr", "list", "-R", "github.com/o/r"],
        ["pr", "list", "--repo=GitHub.com/o/r"],
        ["pr", "view", "https://github.com/o/r/pull/1"],
        ["repo", "view", "o/r", "--json", "name"],
        ["repo", "view"],
        ["search", "code", "https://evil.example", "--repo", "evil.example/o/r"],  # search terms, sent to GH_HOST
    ],
)
def test_gh_allows_a_repo_on_github(args: list[str]) -> None:
    assert gh_allowed(args)


def test_gh_allows_the_host_gh_host_names_too(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GH_HOST", "GHES.corp.example")
    assert gh_allowed(["pr", "list", "-R", "ghes.corp.example/o/r"])
    assert gh_allowed(["pr", "list", "-R", "github.com/o/r"])
    assert not gh_allowed(["pr", "list", "-R", "evil.example/o/r"])


@pytest.mark.parametrize(
    "args",
    [
        ["pr", "list", "--jq", "$ENV"],
        ["pr", "list", "-q", "$ENV.GH_TOKEN"],
        ["pr", "list", "-q$ENV"],
        ["pr", "list", "-q=$ENV"],
        ["pr", "list", "--jq=env"],
        ["pr", "view", "1", "--json", "title", "--jq", ".title, env.GH_ENTERPRISE_TOKEN"],
        ["pr", "list", "--jq", "[env]"],
        ["search", "prs", "x", "--jq", "$ENV"],
    ],
)
def test_gh_refuses_a_jq_filter_that_reads_the_environment(args: list[str]) -> None:
    assert not gh_allowed(args)  # it holds GH_TOKEN


@pytest.mark.parametrize("jq", [".[].title", ".[] | .env", "$env", ".[] | .environment", "map(.title) | length"])
def test_gh_allows_a_jq_filter_that_does_not(jq: str) -> None:
    assert gh_allowed(["pr", "list", "--json", "title", "--jq", jq])


@pytest.fixture
def repo(tmp_path: Path) -> str:
    """A repo on disk as the gate's own checks see one (a HEAD, objects and refs), where no git has run."""
    for d in ("objects/info", "refs/heads"):
        (tmp_path / "r" / ".git" / d).mkdir(parents=True)
    (tmp_path / "r" / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    return os.path.realpath(tmp_path / "r")


def rev_parse(repo: str, top: bool = True) -> subprocess.CompletedProcess[str]:
    """What REV_PARSE prints in that repo: its git dir, the common dir from there, and its worktree when it has one."""
    return subprocess.CompletedProcess([], 0 if top else 128, f"{repo}/.git\n.git\n" + f"{repo}\n" * top, "")


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, repo: str) -> list[list[str]]:
    """gh and git: record the argv and exit 5, so the connector's own exit code shows through. The gate's own looks
    (their output kept) find that repo, with an empty config."""
    calls: list[list[str]] = []

    def run(argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        if not kw.get("capture_output"):
            return subprocess.CompletedProcess(argv, 5)
        return rev_parse(repo) if "rev-parse" in argv else subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(github.subprocess, "run", run)
    return calls


GIT_SAFE = [  # spelled out, not read from github.GIT_SAFE: a switch dropped from it must fail here
    *("--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"),
    *("-c", "safe.bareRepository=explicit", "-c", "grep.fallbackToNoIndex=false", "-c", "gpg.program=gpg"),
    *("-c", "gpg.ssh.program=ssh-keygen", "-c", "gpg.x509.program=gpgsm", "-c", "log.showSignature=false"),
    *("-c", "diff.submodule=short", "-c", "status.submoduleSummary=false", "-c", "submodule.recurse=false"),
]
REV_PARSE = ["rev-parse", "--absolute-git-dir", "--git-common-dir", "--show-toplevel"]  # the repo git finds
LOOK = ["config", "--list", "--show-scope", "-z"]  # the repo's config, each entry's scope first


def exit_code(argv: list[str]) -> Any:
    with pytest.raises(SystemExit) as e:
        github.main(argv)
    return e.value.code


def test_a_read_passes_through_with_its_exit_code(client: list[list[str]], repo: str) -> None:
    assert exit_code(["gh", "pr", "list", "-R", "o/r"]) == 5
    assert exit_code(["git", "-C", repo, "log", "-3"]) == 5
    assert client == [
        ["gh", "pr", "list", "-R", "o/r"],
        ["git", *GIT_SAFE, "-C", repo, *REV_PARSE],  # first the git dir git finds, under the same -C dirs
        ["git", *GIT_SAFE, "-C", repo, *LOOK],  # then the repo's own config
        ["git", *GIT_SAFE, "-C", repo, "log", "--no-textconv", "-3"],
    ]


def test_git_runs_with_lazy_fetch_off_and_gh_with_the_environment_as_it_is(
    monkeypatch: pytest.MonkeyPatch, repo: str
) -> None:
    envs: list[dict[str, str] | None] = []

    def run(argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        envs.append(kw.get("env"))
        return rev_parse(repo) if "rev-parse" in argv else subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(github.subprocess, "run", run)
    monkeypatch.setenv("GH_TOKEN", "t")
    assert (exit_code(["git", "-C", repo, "log"]), exit_code(["gh", "pr", "list"])) == (0, 0)
    *git_envs, gh_env = envs
    assert len(git_envs) == 3  # the gate's two looks, then the read
    for env in git_envs:
        assert (env or {}).get("GIT_NO_LAZY_FETCH") == "1"  # a fetch runs the repo's own transport settings
        assert (env or {}).get("GH_TOKEN") == "t"
    assert gh_env is None


def test_the_read_holds_no_input_of_the_callers_that_the_looks_did_not(
    monkeypatch: pytest.MonkeyPatch, repo: str
) -> None:
    """A repo's config can include /dev/stdin or /dev/fd/N: the read must find there what the gate's looks found."""
    kws: list[dict[str, Any]] = []

    def run(argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        kws.append(kw)
        return rev_parse(repo) if "rev-parse" in argv else subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(github.subprocess, "run", run)
    assert exit_code(["git", "-C", repo, "log"]) == 0
    assert len(kws) == 3  # the gate's two looks, then the read
    for kw in kws:
        assert kw.get("stdin") == subprocess.DEVNULL
        assert (kw.get("close_fds", True), kw.get("pass_fds", ())) == (True, ())


def config_list(*entries: tuple[str, str]) -> str:
    """What git config --list --show-scope -z prints for these (scope, key=value) entries."""
    return "".join(f"{scope}\0{kv.replace('=', chr(10), 1) if '=' in kv else kv}\0" for scope, kv in entries)


def looking_at(monkeypatch: pytest.MonkeyPatch, *answers: subprocess.CompletedProcess[str]) -> list[list[str]]:
    """Each of the gate's looks at the repo gets the next answer, in turn; the read itself is never reached here."""
    calls: list[list[str]] = []
    queue = list(answers)

    def run(argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return queue.pop(0)

    monkeypatch.setattr(github.subprocess, "run", run)
    return calls


def listed(*entries: tuple[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], 0, config_list(*entries), "")


@pytest.mark.parametrize(
    ("entry", "key"),
    [
        (("local", "filter.x.clean=touch /tmp/m"), "filter.x.clean"),
        (("local", "filter.My.Lfs.smudge=x"), "filter.My.Lfs.smudge"),  # a subsection keeps its case and dots
        (("local", "filter.x.process=x"), "filter.x.process"),
        (("worktree", "merge.m.driver=x"), "merge.m.driver"),
        (("local", "pretty.sig=format:%h %G?"), "pretty.sig"),
        (("local", "format.pretty=format:%+GG"), "format.pretty"),
        (
            ("local", "hook.Lint.command=touch /tmp/m"),
            "hook.Lint.command",
        ),  # as a post-index-change hook, git diff runs it
        (("worktree", "core.alternaterefscommand=touch /tmp/m"), "core.alternaterefscommand"),
    ],
)
def test_a_repo_whose_own_config_names_a_command_is_refused(
    monkeypatch: pytest.MonkeyPatch, repo: str, entry: tuple[str, str], key: str
) -> None:
    calls = looking_at(monkeypatch, rev_parse(repo), listed(("global", "user.name=a"), entry))
    assert github.git_refusal(["-C", repo, "status"]) == (
        f"refused: this repo's own config sets {key}, a command git would run on a read"
    )
    assert calls == [["git", *GIT_SAFE, "-C", repo, *REV_PARSE], ["git", *GIT_SAFE, "-C", repo, *LOOK]]


@pytest.mark.parametrize("key", ["core.attributesfile", "mailmap.file"])
def test_a_repo_whose_own_config_names_a_file_git_prints_from_is_refused(
    monkeypatch: pytest.MonkeyPatch, repo: str, key: str
) -> None:
    """git prints an attribute name there it cannot parse, and a mailmap name for an email a commit uses."""
    looking_at(monkeypatch, rev_parse(repo), listed(("worktree", f"{key}=~/.netrc")))
    assert github.git_refusal(["-C", repo, "log"]) == (
        f"refused: this repo's own config sets {key}, which can point git at a file outside the repo"
    )


@pytest.mark.parametrize(
    "entries",
    [
        pytest.param([("global", "filter.lfs.clean=git-lfs clean -- %f")], id="the user's own git-lfs filter"),
        pytest.param([("system", "merge.m.driver=x"), ("command", "filter.x.clean=x")], id="system and -c config"),
        pytest.param([("global", "format.pretty=format:%G?")], id="the user's own signature format"),
        pytest.param([("global", "hook.lint.command=x"), ("global", "core.attributesfile=~/.attrs")], id="user's own"),
        pytest.param([("system", "mailmap.file=/etc/mailmap"), ("local", "mailmap.blob=HEAD:.mailmap")], id="no path"),
        pytest.param([("local", "pretty.short=format:%h %s"), ("local", "filter.x.required")], id="no command"),
        pytest.param([("local", "hook.lint.event=pre-commit")], id="an event for a hook the user's config names"),
        pytest.param([("local", "core.hooksPath=.husky"), ("local", "diff.x.textconv=x")], id="pinned or switched off"),
        pytest.param([("local", "submodule.recurse=true"), ("local", "core.excludesfile=/x")], id="pinned or no echo"),
        pytest.param([], id="no config at all"),
    ],
)
def test_the_users_own_config_or_a_pinned_key_is_not_a_refusal(
    monkeypatch: pytest.MonkeyPatch, repo: str, entries: list[tuple[str, str]]
) -> None:
    looking_at(monkeypatch, rev_parse(repo), listed(*entries))
    assert github.git_refusal(["-C", repo, "log"]) is None


def test_a_core_worktree_is_allowed_only_as_the_checkout_that_holds_its_git_dir(
    monkeypatch: pytest.MonkeyPatch, repo: str
) -> None:
    worktree = listed(("local", "core.worktree=../../../mod"))
    mine = subprocess.CompletedProcess([], 0, "/s/.git/modules/mod\n/s/mod\n", "")
    back = subprocess.CompletedProcess([], 0, "/s/.git/modules/mod\n", "")
    calls = looking_at(monkeypatch, rev_parse(repo), worktree, mine, back)
    assert github.git_refusal(["-C", repo, "log"]) is None  # a submodule's own checkout
    assert calls[2:] == [
        ["git", *GIT_SAFE, "-C", repo, "rev-parse", "--absolute-git-dir", "--show-toplevel"],
        ["git", *GIT_SAFE, "-C", "/s/mod", "rev-parse", "--absolute-git-dir"],  # found again from that checkout
    ]
    refused = "refused: this repo's own config sets core.worktree, which points git at files outside the repo"
    mine = subprocess.CompletedProcess([], 0, "/r/.git\n/outside\n", "")
    gone = subprocess.CompletedProcess([], 128, "", "fatal: not a git repository")
    looking_at(monkeypatch, rev_parse(repo), worktree, mine, gone)
    assert github.git_refusal(["-C", repo, "grep", "-e", "x"]) == refused
    looking_at(
        monkeypatch, rev_parse(repo), worktree, mine, subprocess.CompletedProcess([], 0, "/elsewhere/.git\n", "")
    )
    assert github.git_refusal(["-C", repo, "grep", "-e", "x"]) == refused  # another repo's checkout
    looking_at(monkeypatch, rev_parse(repo), worktree, subprocess.CompletedProcess([], 128, "", "fatal: cannot chdir"))
    assert github.git_refusal(["-C", repo, "diff"]) == refused


@pytest.mark.parametrize(
    ("here", "back"),
    [
        pytest.param("/s/.git/modules/mod\n/s/mod\n\n", "/s/.git/modules/mod\n", id="a worktree name ending in one"),
        pytest.param("/s/.git/modules/mod\n/s/mod\nX\n", "/s/.git/modules/mod\n", id="a worktree name holding one"),
        pytest.param("/s/.git/modules/mod\n/s/mod\n", "/s/.git/modules/mod\n\n", id="a git dir name ending in one"),
        pytest.param("/s/.git/modules/mod\n/s/mod\nX", "/s/.git/modules/mod\n", id="a line that never ends"),
    ],
)
def test_a_core_worktree_check_takes_each_path_as_one_whole_line(
    monkeypatch: pytest.MonkeyPatch, repo: str, here: str, back: str
) -> None:
    """Cut at a line break, or at the end of the output, each path here would name the checkout that holds the git
    dir."""
    worktree = listed(("local", "core.worktree=../../../mod"))
    answers = (subprocess.CompletedProcess([], 0, here, ""), subprocess.CompletedProcess([], 0, back, ""))
    looking_at(monkeypatch, rev_parse(repo), worktree, *answers)
    assert github.git_refusal(["-C", repo, "log"]) == (
        "refused: this repo's own config sets core.worktree, which points git at files outside the repo"
    )


@pytest.mark.parametrize(
    "stderr",
    [
        "fatal: bad config line 3 in file .git/config\n",
        "error: unknown option `show-scope'\nusage: git config list ...\n",  # a git too old for --show-scope
        "fatal: unexpected line in .git/packed-refs: TOPSECRET\n",  # git's errors can quote a file it read
        "",
    ],
)
def test_a_config_git_cannot_read_refuses_the_read_in_the_gates_own_words(
    monkeypatch: pytest.MonkeyPatch, repo: str, stderr: str
) -> None:
    looking_at(monkeypatch, rev_parse(repo), subprocess.CompletedProcess([], 129, "", stderr))
    assert github.git_refusal(["-C", repo, "log"]) == "refused: git could not read this repo's config"


def test_a_refused_repo_never_reaches_the_read(monkeypatch: pytest.MonkeyPatch, repo: str) -> None:
    calls = looking_at(monkeypatch, rev_parse(repo), listed(("local", "filter.x.clean=x")))
    assert exit_code(["git", "-C", repo, "status"]) == (
        "refused: this repo's own config sets filter.x.clean, a command git would run on a read"
    )
    assert calls == [["git", *GIT_SAFE, "-C", repo, *REV_PARSE], ["git", *GIT_SAFE, "-C", repo, *LOOK]]


# ---------- the repo on disk: checked before any git runs, then the index ----------


def links(root: Path, *paths: str, target: str = "/etc/hosts") -> None:
    for p in paths:
        (root / p).parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, root / p)


@pytest.mark.parametrize(
    "path",
    [
        "packed-refs",
        "shallow",
        "info/grafts",
        "objects/info/alternates",
        "BISECT_START",
        "rebase-merge/head-name",
        "refs/heads/main",
        "logs/HEAD",
        "config",
        "worktrees/wt/HEAD",
        "objects/info",
        "objects/pack/multi-pack-index.d/multi-pack-index-chain",
    ],
)
def test_a_symlink_in_the_git_dir_refuses_the_repo_before_any_git_runs(
    monkeypatch: pytest.MonkeyPatch, repo: str, path: str
) -> None:
    calls = looking_at(monkeypatch)
    if (Path(repo) / ".git" / path).is_dir():
        (Path(repo) / ".git" / path).rmdir()  # objects/info, which the repo fixture made
    links(Path(repo) / ".git", path)
    assert github.git_refusal(["-C", repo, "log"]) == (
        f"refused: git would read through {repo}/.git/{path}, a symlink, which can point it at a file outside the repo"
    )
    assert calls == []


@pytest.mark.parametrize(
    "path",
    ["hooks/pre-commit", "hooks", "lfs/objects", "lfs", "modules/sub/packed-refs", "objects/ab/cdef"],
)
def test_the_git_dir_parts_git_never_reads_as_text_may_hold_a_symlink(
    monkeypatch: pytest.MonkeyPatch, repo: str, path: str
) -> None:
    """Hooks are pinned off, git leaves lfs to git-lfs, a submodule's git dir is checked when a read opens it, and git
    prints no line of a loose object."""
    looking_at(monkeypatch, rev_parse(repo), listed())
    links(Path(repo) / ".git", path)
    assert github.git_refusal(["-C", repo, "log"]) is None


def test_a_linked_worktrees_common_dir_is_walked_too(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, repo: str
) -> None:
    wt_git = Path(repo) / ".git" / "worktrees" / "wt"
    wt_git.mkdir(parents=True)
    (wt_git / "HEAD").write_text("ref: refs/heads/wt\n")
    (wt_git / "commondir").write_text("../..\n")
    (tmp_path / "wt").mkdir()
    (tmp_path / "wt" / ".git").write_text(f"gitdir: {wt_git}\n")
    links(Path(repo) / ".git", "packed-refs")
    calls = looking_at(monkeypatch)
    assert github.git_refusal(["-C", str(tmp_path / "wt"), "status"]) == (
        f"refused: git would read through {repo}/.git/packed-refs, a symlink, which can point it at a file outside"
        " the repo"
    )
    assert calls == []


def alternates(objects: Path, *lines: str) -> None:
    (objects / "info").mkdir(parents=True, exist_ok=True)
    (objects / "info" / "alternates").write_text("".join(f"{x}\n" for x in lines))


def test_each_object_dir_the_alternates_chain_names_is_walked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, repo: str
) -> None:
    """A plain alternates file may name an object dir whose own alternates is a symlink: git reads that one too."""
    first, second = tmp_path / "first", tmp_path / "second"
    gone, a_file = tmp_path / "gone", Path(repo) / ".git" / "HEAD"  # git skips each, and says so
    alternates(Path(repo) / ".git" / "objects", "# a comment", "", str(gone), str(a_file), str(first))
    alternates(first, "../second", str(first))  # relative to the dir that names it; and a loop back
    (second / "info").mkdir(parents=True)
    links(second, "info/alternates")
    calls = looking_at(monkeypatch)
    assert github.git_refusal(["-C", repo, "log"]) == (
        f"refused: git would read through {second}/info/alternates, a symlink, which can point it at a file outside"
        " the repo"
    )
    assert calls == []
    (second / "info" / "alternates").unlink()
    alternates(second, str(Path(repo) / ".git" / "objects"))  # a cycle ends once each dir is seen
    looking_at(monkeypatch, rev_parse(repo), listed())
    assert github.git_refusal(["-C", repo, "log"]) is None


def test_an_alternates_pack_dir_is_walked_and_its_loose_objects_are_not(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, repo: str
) -> None:
    """git prints the first line of a multi-pack-index chain it cannot parse, in each object dir it reads."""
    other = tmp_path / "other"
    alternates(Path(repo) / ".git" / "objects", str(other))
    links(other, "ab/cdef")
    looking_at(monkeypatch, rev_parse(repo), listed())
    assert github.git_refusal(["-C", repo, "log"]) is None
    links(other, "pack/multi-pack-index.d/multi-pack-index-chain")
    calls = looking_at(monkeypatch)
    assert github.git_refusal(["-C", repo, "log"]) == (
        f"refused: git would read through {other}/pack/multi-pack-index.d/multi-pack-index-chain, a symlink, which can"
        " point it at a file outside the repo"
    )
    assert calls == []


def test_a_git_dir_part_the_gate_cannot_list_refuses_the_repo(monkeypatch: pytest.MonkeyPatch, repo: str) -> None:
    """A dir with only its search bit set hides a symlink from a walk, while git still opens a file in it by name.
    Faked here, since root can list any dir."""
    hidden = f"{repo}/.git/rebase-merge"
    os.mkdir(hidden)
    scandir = os.scandir

    def listing(path: str) -> Any:
        if path == hidden:
            raise PermissionError(13, "Permission denied", path)
        return scandir(path)

    monkeypatch.setattr(github.os, "scandir", listing)
    calls = looking_at(monkeypatch)
    assert github.git_refusal(["-C", repo, "status"]) == (
        f"refused: the gate cannot list {hidden}, which could hide a symlink from it"
    )
    assert calls == []


def test_a_quoted_alternate_is_refused(monkeypatch: pytest.MonkeyPatch, repo: str) -> None:
    alternates(Path(repo) / ".git" / "objects", '"/elsewhere/obj\\145cts"')
    looking_at(monkeypatch)
    assert github.git_refusal(["-C", repo, "log"]) == (
        "refused: this repo's alternates name an object dir in quotes, which the gate does not read"
    )


@pytest.mark.parametrize(
    ("layout", "message"),
    [
        pytest.param("missing", "refused: git could not change to a -C dir", id="a -C dir that is not there"),
        pytest.param("plain", "refused: not in a git repo (this dir or any above it)", id="no repo here or above"),
        pytest.param("badfile", "refused: not in a git repo (this dir or any above it)", id="a .git file, no gitdir"),
    ],
)
def test_no_git_runs_where_the_gate_finds_no_repo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, layout: str, message: str
) -> None:
    (tmp_path / "plain").mkdir()
    (tmp_path / "badfile").mkdir()
    (tmp_path / "badfile" / ".git").write_text("not a gitfile\n")
    calls = looking_at(monkeypatch)
    assert github.git_refusal(["-C", str(tmp_path), "-C", layout, "log"]) == message
    assert calls == []


def test_the_gate_finds_the_git_dir_as_git_does(tmp_path: Path, repo: str) -> None:
    (Path(repo) / "src" / "deep").mkdir(parents=True)
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / ".git").write_text(f"gitdir: {os.path.relpath(Path(repo) / '.git', tmp_path / 'sub')}\r\n")
    git_dir = f"{repo}/.git"
    assert github.found_git_dir(f"{repo}/src/deep") == git_dir  # the nearest dir above that holds one
    assert github.found_git_dir(git_dir) == git_dir  # inside the git dir itself
    assert github.found_git_dir(os.path.realpath(tmp_path / "sub")) == git_dir  # a gitfile, from its own dir
    assert github.cd(["-C", repo, "-C", "", "-C", "src", "-C", "deep/.."]) == f"{repo}/src"  # -C "" stays put


def test_a_git_dir_other_than_the_one_the_gate_walked_is_refused(monkeypatch: pytest.MonkeyPatch, repo: str) -> None:
    """A GIT_DIR in the environment, or a ceiling that stops git's search: the gate walked no other git dir."""
    elsewhere = subprocess.CompletedProcess([], 0, f"/elsewhere/.git\n.git\n{repo}\n", "")
    for answer in (elsewhere, subprocess.CompletedProcess([], 128, "", "fatal: not a git repository")):
        calls = looking_at(monkeypatch, answer)
        assert github.git_refusal(["-C", repo, "status"]) == "refused: git did not find the git dir the gate checked"
        assert calls == [["git", *GIT_SAFE, "-C", repo, *REV_PARSE]]
    looking_at(monkeypatch, subprocess.CompletedProcess([], 0, f"{repo}/.git\n/elsewhere\n{repo}\n", ""))
    assert github.git_refusal(["-C", repo, "status"]) == "refused: git did not find the git dir the gate checked"


@pytest.mark.parametrize(
    ("code", "printed"),
    [
        pytest.param(0, "{r}/.git\n.git\n{r}/w\nX\n", id="a worktree name holding one"),
        pytest.param(0, "{r}/.git\n.git\n{r}/w\n\n", id="a worktree name ending in one"),
        pytest.param(0, "{r}/.git\n.g\nit\n{r}\n", id="a common dir holding one"),
        pytest.param(128, "{r}/.git\n.git\nX\n", id="no worktree, and a line more"),
    ],
)
def test_a_path_git_prints_with_a_line_break_refuses_the_repo(
    monkeypatch: pytest.MonkeyPatch, repo: str, code: int, printed: str
) -> None:
    """git prints one path a line: read a line at a time, a worktree path cut at its line break names another dir,
    whose index and files the gate would check in place of the ones the read uses."""
    calls = looking_at(monkeypatch, subprocess.CompletedProcess([], code, printed.format(r=repo), ""))
    assert github.git_refusal(["-C", repo, "grep", "-e", "x"]) == (
        "refused: a path of this repo holds a line break, and git prints each path as one line"
    )
    assert calls == [["git", *GIT_SAFE, "-C", repo, *REV_PARSE]]


@pytest.mark.parametrize(
    ("code", "printed"),
    [
        pytest.param(0, "{r}/.git\n.git\n", id="no top line, though git found a worktree"),
        pytest.param(128, "{r}/.git\n.git\n{r}", id="a line that never ends"),
    ],
)
def test_an_answer_of_other_than_a_whole_line_per_path_refuses_the_repo(
    monkeypatch: pytest.MonkeyPatch, repo: str, code: int, printed: str
) -> None:
    """Read as it came, the answer has no worktree, so the gate would check no index and no file."""
    calls = looking_at(monkeypatch, subprocess.CompletedProcess([], code, printed.format(r=repo), ""), listed())
    assert (
        github.git_refusal(["-C", repo, "grep", "-e", "x"]) == "refused: git did not find the git dir the gate checked"
    )
    assert calls == [["git", *GIT_SAFE, "-C", repo, *REV_PARSE]]


def test_a_gitmodules_that_is_a_symlink_refuses_any_read_with_a_worktree(
    monkeypatch: pytest.MonkeyPatch, repo: str
) -> None:
    """git reads it through the link for log -p and show too, but not from a git dir, where it has no worktree."""
    (Path(repo) / ".gitmodules").write_text('[submodule "sub"]\n\tpath = sub\n')
    looking_at(monkeypatch, rev_parse(repo), listed())
    assert github.git_refusal(["-C", repo, "log", "-p"]) is None
    (Path(repo) / ".gitmodules").unlink()
    links(Path(repo), ".gitmodules")
    calls = looking_at(monkeypatch, rev_parse(repo), listed())
    assert github.git_refusal(["-C", repo, "log", "-p"]) == (
        "refused: this repo's .gitmodules is a symlink, which git reads through to the file it points at"
    )
    assert calls == [["git", *GIT_SAFE, "-C", repo, *REV_PARSE], ["git", *GIT_SAFE, "-C", repo, *LOOK]]
    looking_at(monkeypatch, rev_parse(repo, top=False), listed())
    assert github.git_refusal(["-C", repo, "log", "-p"]) is None


def index(*entries: str) -> subprocess.CompletedProcess[str]:
    """What ls-files -z --stage prints for these `mode path` entries."""
    oid = "0" * 40
    return subprocess.CompletedProcess(
        [], 0, "".join(f"{e.split()[0]} {oid} 0\t{e.split(None, 1)[1]}\0" for e in entries), ""
    )


@pytest.mark.parametrize(
    "path",
    ["../../outside/secret.txt", "/etc/hosts", "a/../../x", "./a.txt", "a//b", "a/."],
)
def test_an_index_entry_git_would_not_write_refuses_a_worktree_read(
    monkeypatch: pytest.MonkeyPatch, repo: str, path: str
) -> None:
    """git checks a name when it writes the index, not when it reads one: grep and diff open ../ as written."""
    calls = looking_at(monkeypatch, rev_parse(repo), listed(), index("100644 a.txt", f"100644 {path}"))
    assert github.git_refusal(["-C", repo, "grep", "-e", "x"]) == (
        "refused: this repo's index names a path git would not write (absolute, or with an empty, . or .. part)"
    )
    assert calls[2] == ["git", *GIT_SAFE, "-C", repo, "ls-files", "-z", "--stage"]


@pytest.mark.parametrize("verb", ["grep", "blame", "diff", "status", "ls-files"])
def test_an_index_entry_under_a_symlinked_dir_refuses_a_worktree_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, repo: str, verb: str
) -> None:
    (Path(repo) / "src").mkdir()
    links(Path(repo), "src/d", target=str(tmp_path))
    looking_at(monkeypatch, rev_parse(repo), listed(), index("100644 src/d/e/secret.txt", "100644 src/a.txt"))
    assert github.git_refusal(["-C", repo, verb, "x"]) == (
        "refused: src/d in this repo's worktree is a symlink, so a read of a file under it leaves the repo"
    )


def test_a_read_that_opens_no_worktree_file_skips_the_index(monkeypatch: pytest.MonkeyPatch, repo: str) -> None:
    for read, answers in (
        (["log", "-p"], [rev_parse(repo), listed()]),
        (["status"], [rev_parse(repo, top=False), listed()]),  # in the git dir itself: no worktree
    ):
        calls = looking_at(monkeypatch, *answers)
        assert github.git_refusal(["-C", repo, *read]) is None
        assert len(calls) == 2


def test_a_submodule_git_opens_is_walked_for_symlinks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, repo: str
) -> None:
    """status, diff and ls-files -m read each checked-out submodule's refs: a symlinked packed-refs prints a line."""
    sub_git = Path(repo) / ".git" / "modules" / "sub"
    for d in ("objects", "refs"):
        (sub_git / d).mkdir(parents=True)
    (sub_git / "HEAD").write_text("ref: refs/heads/main\n")
    (Path(repo) / "sub").mkdir()
    (Path(repo) / "sub" / ".git").write_text("gitdir: ../.git/modules/sub\n")
    (Path(repo) / "plain").mkdir()  # a gitlink with no checkout: git opens nothing there
    other = tmp_path / "other" / ".git"  # nor through a gitlink that is a symlink: it refuses one
    for d in ("objects", "refs"):
        (other / d).mkdir(parents=True)
    (other / "HEAD").write_text("ref: refs/heads/main\n")
    links(other, "packed-refs")
    links(Path(repo), "linked", target=str(other.parent))
    entries = index("100644 .gitmodules", "160000 linked", "160000 plain", "160000 sub")
    looking_at(monkeypatch, rev_parse(repo), listed(), entries)
    assert github.git_refusal(["-C", repo, "status"]) is None
    links(sub_git, "packed-refs")
    looking_at(monkeypatch, rev_parse(repo), listed(), entries)
    assert github.git_refusal(["-C", repo, "status"]) == (
        f"refused: git would read through {sub_git}/packed-refs, a symlink, which can point it at a file outside the"
        " repo"
    )


@pytest.mark.parametrize(
    ("read", "refused"),
    [
        (["blame", "d/secret.txt"], True),  # in HEAD only, under a symlinked dir
        (["blame", "--", "d/secret.txt"], True),
        (["blame", "-L", "1,2", "HEAD~1", "--", "a.txt"], False),
        (["blame", "-w", "a.txt", "HEAD"], False),
        (["blame", "d/../a.txt"], False),  # git reads it as a.txt
        (["blame", "-L", "/re/,+2", "a.txt"], False),  # -L's value is no dir
        (["blame", "-L", "/re/", "a.txt"], False),  # nor one in /: git reads a range there, never a path
        (["blame", "-L", "1,2", "d/secret.txt"], True),
    ],
)
def test_a_blame_path_in_a_dir_outside_the_worktree_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, repo: str, read: list[str], refused: bool
) -> None:
    links(Path(repo), "d", target=str(tmp_path))
    looking_at(monkeypatch, rev_parse(repo), listed(), index("100644 a.txt"))
    why = github.git_refusal(["-C", repo, *read])
    assert why == ("refused: blame would read d/secret.txt from a dir outside the worktree" if refused else None)


def test_a_blame_path_from_a_git_dir_is_read_from_the_top(monkeypatch: pytest.MonkeyPatch, repo: str) -> None:
    """Run from outside its worktree (a submodule's git dir), git reads the path from the worktree's top."""
    (Path(repo) / "src").mkdir()
    answer = subprocess.CompletedProcess([], 0, f"{repo}/.git\n.\n{repo}\n", "")
    looking_at(monkeypatch, answer, listed(), index("100644 src/a.txt"))
    assert github.git_refusal(["-C", f"{repo}/.git", "blame", "src/a.txt"]) is None


def test_an_index_git_cannot_list_refuses_a_worktree_read(monkeypatch: pytest.MonkeyPatch, repo: str) -> None:
    looking_at(
        monkeypatch, rev_parse(repo), listed(), subprocess.CompletedProcess([], 128, "", "fatal: index file corrupt")
    )
    assert github.git_refusal(["-C", repo, "diff"]) == "refused: git could not list this repo's index"


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(["diff", "--submodule=diff"], id="an inline diff runs git diff inside the submodule"),
        pytest.param(["log", "-p", "--submodule=diff"], id="log"),
        pytest.param(["show", "--submodule=diff", "HEAD"], id="show"),
        pytest.param(["diff", "--submod=diff"], id="--submodule abbreviated"),
        pytest.param(["diff", "--submodule"], id="a bare --submodule means log, which reads the submodule's repo"),
        pytest.param(["log", "-p", "--submodule=log"], id="log format"),
        pytest.param(["grep", "--recurse-submodules", "-e", "x"], id="grep opens each submodule's repo"),
        pytest.param(["ls-files", "--recurse-sub"], id="ls-files, abbreviated"),
        pytest.param(["status", "--ignore-submodules=none"], id="none brings back the dirty check"),
        pytest.param(["diff", "--ignore-submodules=untracked"], id="untracked too"),
        pytest.param(["status", "--ignore-sub=none"], id="--ignore-submodules abbreviated"),
        pytest.param(["status", "--no-ignore-submodules"], id="status's negation drops the pin"),
        pytest.param(["status", "-s", "--no-ignore-sub"], id="the negation abbreviated"),
    ],
)
def test_an_option_value_that_undoes_a_submodule_pin_is_refused(args: list[str]) -> None:
    assert not git_ok(args)


@pytest.mark.parametrize(
    "args",
    [
        ["show", "--submodule=short", "HEAD"],
        ["log", "-p", "--submodule=short"],
        ["status", "--ignore-submodules"],
        ["status", "--ignore-submodules=all"],
        ["diff", "--ignore-submodules=dirty", "--ignore-space-change", "--ignore-blank-lines"],
        ["status", "--ignored"],
        ["log", "--stat", "--summary"],
    ],
)
def test_the_submodule_options_that_keep_git_out_of_it_are_allowed(args: list[str]) -> None:
    assert git_ok(args)


@pytest.mark.parametrize(
    "argv",
    [
        ["gh"],
        ["gh", "pr", "merge", "1"],
        ["git"],
        ["git", "-c", "x=y", "log"],
        ["git", "log", "--output=/x"],
        ["git", "grep", "-iOtouch /tmp/x", "x"],
        ["git", "grep", "--open=touch /tmp/x", "x"],
        ["git", "diff", "--no-index", "/etc/passwd", "/dev/null"],
        ["git", "blame", "--contents", "/etc/passwd", "a"],
        ["git", "describe", "--dirty"],
        ["gh", "pr", "list", "-R", "evil.example/o/r"],
        ["gh", "pr", "list", "--jq", "$ENV"],
        ["hg", "log"],
    ],
)
def test_a_refusal_never_reaches_gh_or_git(argv: list[str], client: list[list[str]]) -> None:
    assert str(exit_code(argv)).startswith("refused: ")
    assert client == []


@pytest.mark.parametrize("tool", ["gh", "git"])
def test_a_missing_tool_says_so(tool: str, monkeypatch: pytest.MonkeyPatch, repo: str) -> None:
    def missing(argv: list[str], **kw: Any) -> None:
        raise FileNotFoundError

    monkeypatch.setattr(github.subprocess, "run", missing)
    args = ["pr", "list"] if tool == "gh" else ["-C", repo, "log"]
    assert exit_code([tool, *args]) == f"{tool} not found — install it (see this file's header)."
