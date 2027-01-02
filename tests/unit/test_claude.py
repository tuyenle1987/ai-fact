"""claude.py: the exact flags of every claude call the app makes, and where each one runs."""

import json
import os
import shlex
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from ai_fact import claude
from tests.conftest import Sandbox


@pytest.fixture
def bin_(sandbox: Sandbox) -> str:
    return str(sandbox.claude)


def test_safe_tools_drops_flags_and_non_strings() -> None:
    assert claude.safe_tools(["Bash(ls *)", "--dangerously-skip-permissions", 3, None, "-x", "Read"]) == [
        "Bash(ls *)",
        "Read",
    ]


def test_playbook_argv(bin_: str) -> None:
    argv = claude.playbook_argv(model="opus", tools=["Bash(ai-fact knowledge *)", "-p"], skill="SKILL", prompt="go")
    assert argv == [
        *[bin_, "-p", "--model", "opus", "--restricted", "--tools", "Bash", "--permission-mode", "dontAsk"],
        *["--allowedTools", "Bash(ai-fact knowledge *)"],
        *["--output-format", "stream-json", "--verbose", "--append-system-prompt", "SKILL", "go"],
    ]
    assert "--allowedTools" not in claude.playbook_argv(model="opus", tools=[], skill="S", prompt="p")


def test_agent_argv_creates_a_session_with_its_persona(bin_: str) -> None:
    argv = claude.agent_argv(
        prompt="hi",
        model="opus",
        effort="max",
        tools=["Read"],
        session_id="s1",
        create=True,
        persona="P",
        version="2.1.0",
    )
    assert argv == [
        *[bin_, "-p", "--model", "opus", "--effort", "max"],
        *["--restricted", "--tools", "Bash", "--permission-mode", "dontAsk", "--allowedTools", "Read"],
        *["--session-id", "s1", "--append-system-prompt", "P", "hi"],
    ]


def test_agent_argv_resumes_and_a_meeting_forks_without_saving_both_with_the_persona(bin_: str) -> None:
    common = {"prompt": "hi", "model": "opus", "effort": "", "tools": [], "session_id": "s1", "create": False}
    assert claude.agent_argv(**common, version="2.1.0") == [
        *[bin_, "-p", "--model", "opus", "--restricted", "--tools", "Bash", "--permission-mode", "dontAsk"],
        *["--resume", "s1", "hi"],
    ]
    assert claude.agent_argv(**common, persona="P", version="2.1.0")[-5:] == [
        *["--resume", "s1", "--append-system-prompt", "P", "hi"]
    ]
    forked = claude.agent_argv(**common, fork=True, persona="P", version="2.1.0")
    assert forked[-7:] == [
        *["--resume", "s1", "--fork-session", "--no-session-persistence", "--append-system-prompt", "P", "hi"]
    ]


@pytest.mark.parametrize(
    ("version", "off"),
    [("2.1.266", False), ("2.1.267", True), ("2.1.300", True), (None, False), ("next", True)],
)
@pytest.mark.parametrize(("create", "fork"), [(True, False), (False, False), (False, True)])
def test_an_agents_turn_reads_its_persona_as_it_is_now_on_claude_code_2_1_267_or_newer(
    version: str | None, off: bool, create: bool, fork: bool
) -> None:
    turn = {"prompt": "hi", "model": "opus", "effort": "", "tools": [], "session_id": "s1", "persona": "P"}
    argv = claude.agent_argv(**turn, create=create, fork=fork, version=version)
    snapshot = ["--system-prompt-snapshot", "off"] if off else []  # as text, 2.1.99 sorts after 2.1.267
    assert argv[argv.index("--append-system-prompt") :] == ["--append-system-prompt", "P", *snapshot, "hi"]


def test_a_side_question_asks_a_copy_of_the_session_that_has_no_tools_and_is_never_saved(bin_: str) -> None:
    assert claude.side_argv(prompt="what now?", session_id="s1") == [
        *[bin_, "-p", "--model", "opus", "--restricted", "--strict-mcp-config", "--tools", ""],
        *["--resume", "s1", "--fork-session", "--no-session-persistence", "what now?"],
    ]


def test_job_argv(bin_: str) -> None:
    base = [bin_, "-p", "--model", "opus", "--restricted", "--strict-mcp-config", "--tools", ""]
    base += ["--no-session-persistence", "--output-format", "stream-json", "--verbose", "--include-partial-messages"]
    assert claude.job_argv(model="opus") == base
    schema = {"type": "object", "required": ["changes"]}
    assert claude.job_argv(model="opus", system="SYS", schema=schema) == [
        *base,
        *["--system-prompt", "SYS", "--json-schema", json.dumps(schema)],
    ]
    worker = claude.job_argv(model="opus", playbook="PB")
    assert worker[-2] == "--system-prompt"
    assert worker[-1].startswith("You are an AI agent doing real work")
    assert worker[-1].endswith("follow it.\n\nPB")


def test_reason_and_usage_argv(bin_: str) -> None:
    assert claude.reason_argv("Q") == [
        *[bin_, "-p", "--model", "opus", "--restricted", "--strict-mcp-config", "--tools", ""],
        *["--no-session-persistence", "Q"],
    ], "no tools, no MCP, and no session saved"
    assert claude.usage_argv() == [
        *[bin_, "-p", "--model", "haiku", "--restricted", "--strict-mcp-config", "--tools", ""],
        *["--no-session-persistence", "--system-prompt", "Reply with ok.", "--output-format", "json"],
    ]


def test_the_advisor_has_no_tools_and_reads_its_context_file_as_it_is_now_on_every_turn(
    bin_: str, tmp_path: Path
) -> None:
    context = tmp_path / "advisor-context.md"
    flags = [bin_, "-p", "--restricted", "--strict-mcp-config", "--tools", ""]
    flags += ["--append-system-prompt-file", str(context), "--system-prompt-snapshot", "off"]
    assert claude.advisor_argv(prompt="hi", context=context, session_id="s1", create=True, version="2.1.267") == [
        *flags,
        *["--session-id", "s1", "hi"],
    ]
    assert claude.advisor_argv(prompt="hi", context=context, session_id="s1", create=False, version="2.1.267") == [
        *flags,
        *["--resume", "s1", "hi"],
    ]


@pytest.mark.parametrize(
    ("version", "off"),
    [
        *[("2.1.99", False), ("2.1.266", False), ("2.1.267", True), ("2.1.300", True), ("10.0.0", True)],
        *[(None, True), ("next", True)],  # one that does not parse keeps the flag, as before
    ],
)
def test_the_snapshot_goes_off_only_on_claude_code_2_1_267_or_newer_compared_number_by_number(
    tmp_path: Path, version: str | None, off: bool
) -> None:
    argv = claude.advisor_argv(prompt="hi", context=tmp_path, session_id="s1", create=False, version=version)
    assert (argv[-5:-3] == ["--system-prompt-snapshot", "off"]) is off  # as text, 2.1.99 sorts after 2.1.267


# Each option the advisor passes and the Claude Code it is known from, by Claude Code's changelog: --restricted and
# --system-prompt-snapshot from the releases that added them, the rest from the oldest release whose notes already
# name them, which may be later than the one they came in.
KNOWN_FROM = {
    "-p": "0.2.59",  # "Bugfixes for non-interactive mode (-p)"
    "--resume": "0.2.93",  # 'Resume conversations ... with "claude --continue" and "claude --resume"'
    "--session-id": "2.0.73",  # "Added support for custom session IDs when forking sessions with `--session-id` ..."
    "--tools": "2.1.0",  # "Added `--tools` flag support in interactive mode ..."
    "--append-system-prompt-file": "2.1.69",  # "Improved documentation to clarify that `--append-system-prompt-file`"
    "--strict-mcp-config": "2.1.143",  # "`/bg` now preserves ... and `--strict-mcp-config`"
    "--restricted": "2.1.248",  # "Added `--restricted` ..."
    "--system-prompt-snapshot": "2.1.267",  # "Added `--system-prompt-snapshot off` ..."
}
OLDEST = "2.1.248"  # the oldest Claude Code the advisor runs on: it always passes --restricted


def numbers(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in version.split("."))


def test_every_option_the_advisor_passes_is_known_to_the_claude_code_it_goes_to(tmp_path: Path) -> None:
    def options(version: str | None) -> set[str]:
        """Every option the advisor passes that Claude Code, making its session and resuming it."""
        argvs = [
            claude.advisor_argv(prompt="hi", context=tmp_path, session_id="s1", create=c, version=version)
            for c in (True, False)
        ]
        return {a for argv in argvs for a in argv[1:] if a.startswith("-")}

    newer = [v for v in KNOWN_FROM.values() if numbers(v) > numbers(OLDEST)]
    # the oldest it runs on, and the release just before each newer option's (2.1.267 gives 2.1.266)
    versions = [OLDEST, *(".".join(map(str, (*numbers(v)[:-1], numbers(v)[-1] - 1))) for v in newer)]
    unknown = options(None).union(*map(options, versions)) - KNOWN_FROM.keys()  # None: a version that does not parse
    assert not unknown, f"add {sorted(unknown)} to KNOWN_FROM, with the Claude Code version each is known from"
    for v in versions:
        too_new = sorted(o for o in options(v) if numbers(KNOWN_FROM[o]) > numbers(v))
        assert not too_new, f"Claude Code {v} does not know {too_new}: pass each only to a version that does"


def test_every_call_runs_in_the_data_dir_with_ai_fact_first_on_path(sandbox: Sandbox) -> None:
    assert not sandbox.data.exists()
    claude.agent_turn(prompt="hi", model="opus", effort="medium", tools=[], session_id="s", create=True, version=None)
    claude.reason("why?")
    claude.read_usage()
    p = claude.start_playbook(model="opus", tools=[], skill="S", prompt="p")
    assert p.stdout is not None
    p.stdout.read()
    p.wait()
    job = claude.start_job(model="opus", schema={"required": ["cases"]})
    assert job.stdin is not None
    assert job.stdout is not None
    job.stdin.write("prompt on stdin")
    job.stdin.close()
    job.stdout.read()
    job.wait()
    claude.side_question("what now?", session_id="s")
    calls = sandbox.claude_calls()
    assert len(calls) == 6
    for c in calls:
        assert Path(c["cwd"]).resolve() == sandbox.data.resolve()
        assert c["path"].split(os.pathsep)[0] == str(sandbox.data / "bin")
    assert calls[2]["stdin"] == "/usage"
    assert calls[4]["stdin"] == "prompt on stdin"


def test_agent_turn_returns_the_reply_or_the_error(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    turn = {"model": "opus", "effort": "", "tools": [], "session_id": "s9", "version": "2.1.0"}
    rc, out = claude.agent_turn(prompt="fix it", create=True, **turn)
    assert (rc, out) == (0, "fake reply (session s9) to: fix it\ndone. LOOKS GOOD")
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")
    assert claude.agent_turn(prompt="x", create=False, **turn) == (1, "error: session gone")


def test_the_version_an_agents_turn_goes_by_is_asked_once_per_process(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_VERSION", "2.1.300 (Claude Code)")
    assert claude.agent_version() == claude.agent_version() == "2.1.300"
    assert [c["argv"] for c in sandbox.claude_calls()] == [["--version"]]
    assert claude.installed_version() == "2.1.300", "the advisor asks each time"
    assert len(sandbox.claude_calls()) == 2


def test_a_version_probe_that_gave_nothing_is_asked_again_on_the_next_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter([None, "2.1.300", "2.1.999"])
    monkeypatch.setattr(claude, "installed_version", lambda: next(answers))
    assert claude.agent_version() is None
    assert claude.agent_version() == claude.agent_version() == "2.1.300", "kept once it answered"


def test_a_side_question_returns_the_reply_and_never_the_error(monkeypatch: pytest.MonkeyPatch) -> None:
    assert claude.side_question("what now?", session_id="s9") == (
        0,
        "fake reply (session s9) to: what now?\ndone. LOOKS GOOD",
    )
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")
    assert claude.side_question("what now?", session_id="s9") == (1, ""), "what claude printed on stderr is no answer"


def test_a_missing_binary_raises_file_not_found(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AI_FACT_CLAUDE", str(tmp_path / "no-such-claude"))
    with pytest.raises(FileNotFoundError):
        claude.reason("q")


def test_agents_find_this_install_and_nothing_else_first_on_path(sandbox: Sandbox) -> None:
    path = claude.env()["PATH"].split(os.pathsep)
    assert path[0] == str(sandbox.data / "bin")
    assert path[1:] == [p for p in os.environ["PATH"].split(os.pathsep) if p]
    assert sorted(p.name for p in (sandbox.data / "bin").iterdir()) == ["ai-fact"]  # no venv python3 to shadow
    r = subprocess.run(
        ["ai-fact", "connector", "github", "--selfcheck"], env=claude.env(), capture_output=True, text=True
    )
    assert (r.returncode, r.stdout) == (0, "selfcheck OK\n")


def test_the_shim_follows_how_ai_fact_runs(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    claude.env()
    monkeypatch.setattr(claude.paths, "ai_fact_command", lambda: [sys.executable, "-m", "ai_fact"])
    claude.env()
    shim = (sandbox.data / "bin" / "ai-fact").read_text()
    assert shim == f'#!/bin/sh\nexec {shlex.join([sys.executable, "-m", "ai_fact"])} "$@"\n'
    r = subprocess.run([sandbox.data / "bin" / "ai-fact", "run"], capture_output=True, text=True)
    assert (r.returncode, r.stdout) == (2, "usage: ai-fact run <slug> [TICKET_KEY]\n")


def test_the_binary_is_looked_up_at_each_call(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_FACT_CLAUDE", "/opt/other/claude")
    assert claude.reason_argv("q")[0] == claude.usage_argv()[0] == "/opt/other/claude"
    monkeypatch.delenv("AI_FACT_CLAUDE")
    assert claude.job_argv(model="opus")[0] == str(sandbox.claude), "else the claude first on PATH"


def test_the_shim_is_rewritten_only_when_it_changes(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    claude.env()
    shim = sandbox.data / "bin" / "ai-fact"
    first = shim.stat().st_ino
    claude.env()
    assert shim.stat().st_ino == first, "an unchanged shim was replaced"
    shim.write_text("#!/bin/sh\nexit 9\n")  # an older install's shim
    claude.env()
    assert shim.read_text().startswith("#!/bin/sh\nexec ")
    assert os.access(shim, os.X_OK)


def test_two_requests_writing_a_new_shim_at_once_both_get_it(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    """The server answers on several threads: a page's first load reads the usage and the advisor's status at once,
    and in a new data dir each call writes the shim."""
    both_written = threading.Barrier(2)
    move = os.replace

    def replace(src: str, dst: str) -> None:
        both_written.wait(timeout=5)  # each thread has written its temporary file before either moves it
        move(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    failed: list[BaseException] = []

    def call() -> None:
        try:
            claude.env()
        except Exception as e:
            failed.append(e)

    threads = [threading.Thread(target=call) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert failed == []
    assert [p.name for p in (sandbox.data / "bin").iterdir()] == ["ai-fact"], "no temporary file is left"
    assert (sandbox.data / "bin" / "ai-fact").read_text().startswith("#!/bin/sh\nexec ")


def test_path_keeps_one_shim_and_drops_empty_entries(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    shim = str(sandbox.data / "bin")
    monkeypatch.setenv("PATH", os.pathsep.join([str(sandbox.bin), "", shim, "/usr/bin"]))
    assert claude.env()["PATH"] == os.pathsep.join([shim, str(sandbox.bin), "/usr/bin"])
