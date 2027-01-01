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
@pytest.mark.parametrize("flag", ["--output", "-O", "--open-files-in-pager", "--ext-diff", "--textconv"])
@pytest.mark.parametrize("verb", ["log", "diff", "grep", "show"])
def test_each_flag_that_writes_a_file_or_runs_a_command_is_refused(flag: str, verb: str) -> None:
    assert not git_ok([verb, flag])
    assert not git_ok([verb, f"{flag}=x"])
    assert not git_ok(["-C", "/r", verb, "a", f"{flag}x"])


@pytest.mark.xfail(strict=True, reason="known gap in the git gate (see open issues); drop this mark once it is fixed")
@pytest.mark.parametrize(
    "args",
    [
        pytest.param(["grep", "-iOtouch /tmp/x", "x"], id="-O bundled after another short flag"),
        pytest.param(["grep", "--open=touch /tmp/x", "x"], id="--open-files-in-pager abbreviated"),
    ],
)
def test_a_pager_command_in_another_spelling_is_refused(args: list[str]) -> None:
    assert not git_ok(args)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """gh and git: record the argv and exit 5, so the connector's own exit code shows through."""
    calls: list[list[str]] = []
    monkeypatch.setattr(
        github.subprocess, "run", lambda argv: calls.append(argv) or subprocess.CompletedProcess(argv, 5)
    )
    return calls


def exit_code(argv: list[str]) -> Any:
    with pytest.raises(SystemExit) as e:
        github.main(argv)
    return e.value.code


def test_a_read_passes_through_with_its_exit_code(client: list[list[str]]) -> None:
    assert exit_code(["gh", "pr", "list", "-R", "o/r"]) == 5
    assert exit_code(["git", "-C", "/r", "log", "-3"]) == 5
    assert client == [["gh", "pr", "list", "-R", "o/r"], ["git", "-C", "/r", "log", "-3"]]


@pytest.mark.parametrize(
    "argv",
    [
        ["gh"],
        ["gh", "pr", "merge", "1"],
        ["git"],
        ["git", "-c", "x=y", "log"],
        ["git", "log", "--output=/x"],
        ["hg", "log"],
    ],
)
def test_a_refusal_never_reaches_gh_or_git(argv: list[str], client: list[list[str]]) -> None:
    assert str(exit_code(argv)).startswith("refused: ")
    assert client == []


@pytest.mark.parametrize("tool", ["gh", "git"])
def test_a_missing_tool_says_so(tool: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(argv: list[str]) -> None:
        raise FileNotFoundError

    monkeypatch.setattr(github.subprocess, "run", missing)
    args = ["pr", "list"] if tool == "gh" else ["log"]
    assert exit_code([tool, *args]) == f"{tool} not found — install it (see this file's header)."
