"""The GitHub connector's read-only gate: the old `github.py --selfcheck` asserts, one test each, plus the command."""

import subprocess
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
    [  # after the verb: the repo's external diff, textconv and ignore-revs file turned off
        (["diff", "HEAD"], ["diff", "--topo-order", "--no-ext-diff", "--no-textconv", "HEAD"]),
        (
            ["-C", "/r", "-C", "s", "blame", "a"],
            ["-C", "/r", "-C", "s", "blame", "--no-textconv", "--no-ignore-revs-file", "a"],
        ),
        (["log", "-p"], ["log", "--no-textconv", "-p"]),
        (["show", "HEAD"], ["show", "--no-textconv", "HEAD"]),
        (["status"], ["status"]),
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
def client(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """gh and git: record the argv and exit 5, so the connector's own exit code shows through."""
    calls: list[list[str]] = []
    monkeypatch.setattr(
        github.subprocess, "run", lambda argv, **kw: calls.append(argv) or subprocess.CompletedProcess(argv, 5)
    )
    return calls


GIT_SAFE = [  # spelled out, not read from github.GIT_SAFE: a switch dropped from it must fail here
    *("--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"),
    *("-c", "safe.bareRepository=explicit", "-c", "grep.fallbackToNoIndex=false", "-c", "gpg.program=gpg"),
    *("-c", "gpg.ssh.program=ssh-keygen", "-c", "gpg.x509.program=gpgsm"),
]


def exit_code(argv: list[str]) -> Any:
    with pytest.raises(SystemExit) as e:
        github.main(argv)
    return e.value.code


def test_a_read_passes_through_with_its_exit_code(client: list[list[str]]) -> None:
    assert exit_code(["gh", "pr", "list", "-R", "o/r"]) == 5
    assert exit_code(["git", "-C", "/r", "log", "-3"]) == 5
    assert client == [["gh", "pr", "list", "-R", "o/r"], ["git", *GIT_SAFE, "-C", "/r", "log", "--no-textconv", "-3"]]


def test_git_runs_with_lazy_fetch_off_and_gh_with_the_environment_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    envs: list[dict[str, str] | None] = []

    def run(argv: list[str], env: dict[str, str] | None) -> subprocess.CompletedProcess[bytes]:
        envs.append(env)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(github.subprocess, "run", run)
    monkeypatch.setenv("GH_TOKEN", "t")
    assert (exit_code(["git", "log"]), exit_code(["gh", "pr", "list"])) == (0, 0)
    git_env, gh_env = envs
    assert (git_env or {}).get("GIT_NO_LAZY_FETCH") == "1"  # a fetch runs the repo's own transport settings
    assert (git_env or {}).get("GH_TOKEN") == "t"
    assert gh_env is None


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
def test_a_missing_tool_says_so(tool: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(argv: list[str], **kw: Any) -> None:
        raise FileNotFoundError

    monkeypatch.setattr(github.subprocess, "run", missing)
    args = ["pr", "list"] if tool == "gh" else ["log"]
    assert exit_code([tool, *args]) == f"{tool} not found — install it (see this file's header)."
