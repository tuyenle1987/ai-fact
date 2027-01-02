"""The one place that builds and runs `claude` commands.

Each kind of call keeps its exact flags. Every one runs with cwd = the data dir (so an agent's
--resume finds the session it made) and with the data dir's bin/ first on PATH, so the
`ai-fact ...` commands a prompt tells an agent to run are the ones installed with this app.
Callers keep their own streaming, timeouts and error handling.
"""

import functools
import json
import os
import re
import shlex
import subprocess
import threading
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from ai_fact import board, paths

SNAPSHOT_OFF = (2, 1, 267)  # the first Claude Code with --system-prompt-snapshot


def older(version: str | None, than: tuple[int, ...]) -> bool:
    """Whether a Claude Code version such as "2.1.266" comes before `than`, number by number, so 2.1.99 comes before
    2.1.267. False for one that does not start with a number: it gets the flags the newest gets."""
    m = re.match(r"\d+(?:\.\d+)*", version or "")
    return m is not None and tuple(int(n) for n in m[0].split(".")) < than


def safe_tools(tools: Iterable[object]) -> list[str]:
    """Tools come from a stored spec: never let one inject a CLI flag (a leading '-')."""
    return [t for t in tools if isinstance(t, str) and not t.startswith("-")]


def workdir() -> Path:
    d = paths.data_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def env() -> dict[str, str]:
    """This environment with bin/ in the data dir first on PATH. bin/ holds only an `ai-fact` that runs this
    install: putting the install's own folder first would hand agents its venv's python3 too."""
    shim, e = paths.bin_dir(), dict(os.environ)
    exe, body = shim / "ai-fact", f'#!/bin/sh\nexec {shlex.join(paths.ai_fact_command())} "$@"\n'
    if not exe.exists() or exe.read_text() != body:
        shim.mkdir(parents=True, exist_ok=True)
        tmp = shim / f".ai-fact.{os.getpid()}.{threading.get_ident()}"  # per thread: two requests may write at once
        tmp.write_text(body)
        tmp.chmod(0o755)
        os.replace(tmp, exe)  # atomic: a run starting at the same moment sees the old file or the new one
    rest = [p for p in e.get("PATH", "").split(os.pathsep) if p and p != str(shim)]
    e["PATH"] = os.pathsep.join([str(shim), *rest])
    return e


# ---------- argv builders: the exact flags of each call ----------


def playbook_argv(*, model: str, tools: Iterable[object], skill: str, prompt: str) -> list[str]:
    """A watcher or single-session workflow run (the runner): restricted, dontAsk, streamed."""
    argv = [
        paths.claude_bin(),
        "-p",
        "--model",
        model,
        "--restricted",
        "--tools",
        "Bash",
        "--permission-mode",
        "dontAsk",
    ]
    allowed = safe_tools(tools)
    if allowed:
        argv += ["--allowedTools", *allowed]
    # stream-json prints each step as it happens, so the log fills in live
    return [*argv, "--output-format", "stream-json", "--verbose", "--append-system-prompt", skill, prompt]


def agent_argv(
    *,
    prompt: str,
    model: str,
    effort: str | None,
    tools: Iterable[object],
    session_id: str,
    create: bool,
    version: str | None,
    persona: str | None = None,
    fork: bool = False,
) -> list[str]:
    """One workflow step or meeting turn in an agent's own session: made with --session-id the first time,
    else --resume'd. fork resumes a copy that is never saved, so the agent's own session stays as it was. The
    persona goes on every turn, and with the snapshot off a resumed turn reads it as it is now; the flag came in
    2.1.267 (version: the installed one's), so older ones go without, as advisor_argv does."""
    argv = [paths.claude_bin(), "-p", "--model", model, *(["--effort", effort] if effort else [])]
    argv += ["--restricted", "--tools", "Bash", "--permission-mode", "dontAsk"]
    allowed = safe_tools(tools)
    if allowed:
        argv += ["--allowedTools", *allowed]
    if create:
        argv += ["--session-id", session_id]
    else:
        argv += ["--resume", session_id, *(["--fork-session", "--no-session-persistence"] if fork else [])]
    if persona is not None:
        # an unknown version goes without it: Claude Code before 2.1.267 has no such flag
        snapshot = [] if version is None or older(version, SNAPSHOT_OFF) else ["--system-prompt-snapshot", "off"]
        argv += ["--append-system-prompt", persona, *snapshot]
    return [*argv, prompt]


def job_argv(
    *,
    model: str,
    system: str | None = None,
    schema: Mapping[str, Any] | None = None,
    playbook: str | None = None,
) -> list[str]:
    """Discovery, pruning and the note-taker: no tools, no MCP, no saved session (so the miner never
    mines itself). The prompt goes on stdin."""
    argv = [paths.claude_bin(), "-p", "--model", model, "--restricted", "--strict-mcp-config", "--tools", ""]
    argv += ["--no-session-persistence", "--output-format", "stream-json", "--verbose", "--include-partial-messages"]
    if system:
        argv += ["--system-prompt", system]
    if playbook:
        argv += [
            "--system-prompt",
            "You are an AI agent doing real work for a software team. "
            "When the playbook below fits the request, follow it.\n\n" + playbook,
        ]
    if schema:
        argv += ["--json-schema", json.dumps(schema)]
    return argv


def reason_argv(prompt: str) -> list[str]:
    """An agent answering a question from its memory (the page's click-to-ask for an agent with no session yet), as
    side_argv runs: no tools and no MCP, and nothing of it is saved as a session."""
    return [
        paths.claude_bin(),
        *["-p", "--model", "opus", "--restricted", "--strict-mcp-config", "--tools", ""],
        *["--no-session-persistence", prompt],
    ]


def side_argv(*, prompt: str, session_id: str) -> list[str]:
    """The page's click-to-ask put to a copy of an agent's session, like Claude Code's /btw: no tools and no MCP,
    and the copy is never saved, so the agent's own session stays as it was."""
    return [
        paths.claude_bin(),
        *["-p", "--model", "opus", "--restricted", "--strict-mcp-config", "--tools", ""],
        *["--resume", session_id, "--fork-session", "--no-session-persistence", prompt],
    ]


def usage_argv() -> list[str]:
    """Claude Code's own /usage text: local, no model call. The haiku flags only matter if that changes."""
    return [
        paths.claude_bin(),
        *["-p", "--model", "haiku", "--restricted", "--strict-mcp-config", "--tools", ""],
        *["--no-session-persistence", "--system-prompt", "Reply with ok.", "--output-format", "json"],
    ]


def advisor_argv(*, prompt: str, context: Path, session_id: str, create: bool, version: str | None) -> list[str]:
    """The setup advisor's turn in its one session, made with --session-id the first time, else --resume'd. No tools
    and no MCP: it tells the person where to click. Its context file goes on every turn, and with the snapshot off a
    resumed turn reads it as it is now; the flag came in 2.1.267 with the record it turns off: older ones go without.
    No --model: the account's default answers, since a new account's plan may not include a model named here."""
    snapshot = [] if older(version, SNAPSHOT_OFF) else ["--system-prompt-snapshot", "off"]
    return [
        paths.claude_bin(),
        *["-p", "--restricted", "--strict-mcp-config", "--tools", ""],
        *["--append-system-prompt-file", str(context), *snapshot],
        *["--session-id" if create else "--resume", session_id, prompt],
    ]


def version_argv() -> list[str]:
    return [paths.claude_bin(), "--version"]


def auth_status_argv() -> list[str]:
    """One JSON object. Only its loggedIn field is read: the rest names the account."""
    return [paths.claude_bin(), "auth", "status", "--json"]


def auth_login_argv() -> list[str]:
    """Opens Claude's sign-in page in the default browser, then waits for the page to call it back."""
    return [paths.claude_bin(), "auth", "login"]


# ---------- running them ----------


def start_playbook(*, model: str, tools: Iterable[object], skill: str, prompt: str) -> subprocess.Popen[str]:
    argv = playbook_argv(model=model, tools=tools, skill=skill, prompt=prompt)
    return subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        cwd=workdir(),
        env=env(),
    )


def agent_turn(
    *,
    prompt: str,
    model: str,
    effort: str | None,
    tools: Iterable[object],
    session_id: str,
    create: bool,
    version: str | None,
    persona: str | None = None,
    fork: bool = False,
    timeout: float = 1800,
) -> tuple[int, str]:
    """The return code and the reply (stdout, else stderr). Raises FileNotFoundError / TimeoutExpired."""
    argv = agent_argv(
        prompt=prompt,
        model=model,
        effort=effort,
        tools=tools,
        session_id=session_id,
        create=create,
        version=version,
        persona=persona,
        fork=fork,
    )
    r = subprocess.run(
        argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, cwd=workdir(), env=env()
    )
    return r.returncode, (r.stdout or r.stderr or "").strip()


def start_job(
    *,
    model: str,
    system: str | None = None,
    schema: Mapping[str, Any] | None = None,
    playbook: str | None = None,
) -> subprocess.Popen[str]:
    """Started with stdin open: Linux caps one argument at 128 KB, and a grouping prompt can be bigger."""
    argv = job_argv(model=model, system=system, schema=schema, playbook=playbook)
    return subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        cwd=workdir(),
        env=env(),
    )


def reason(prompt: str, *, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        reason_argv(prompt), capture_output=True, text=True, timeout=timeout, cwd=workdir(), env=env()
    )


def side_question(prompt: str, *, session_id: str, timeout: float = 120) -> tuple[int, str]:
    """The return code and stdout. Raises FileNotFoundError / TimeoutExpired."""
    r = subprocess.run(
        side_argv(prompt=prompt, session_id=session_id),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=workdir(),
        env=env(),
    )
    return r.returncode, r.stdout.strip()


def read_usage(*, timeout: float = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        usage_argv(), input="/usage", capture_output=True, text=True, timeout=timeout, cwd=workdir(), env=env()
    )


def _run(argv: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """Stdin closed; a byte that is not UTF-8 is read as U+FFFD, never a crash."""
    return subprocess.run(
        argv,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        cwd=workdir(),
        env=env(),
    )


def version(*, timeout: float = 10) -> subprocess.CompletedProcess[str]:
    """Raises FileNotFoundError / TimeoutExpired, as the calls below do."""
    return _run(version_argv(), timeout)


def installed_version() -> str | None:
    """The version `claude --version` printed first ("2.1.358 (Claude Code)" gives 2.1.358), or None when it did not
    run or printed nothing."""
    try:
        r = version()
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = r.stdout.strip().splitlines()
    if r.returncode != 0 or not lines:
        return None
    return board.clean(re.sub(r"\s*\(Claude Code\)\s*$", "", lines[0]))[:100] or None


@functools.cache
def _agent_version() -> str:
    v = installed_version()
    if v is None:  # functools.cache keeps no exception: the next turn asks again
        raise LookupError("claude --version gave no version")
    return v


def agent_version() -> str | None:
    """installed_version(), asked once per process once it answers: every agent turn goes by it."""
    try:
        return _agent_version()
    except LookupError:
        return None


def auth_status(*, timeout: float = 15) -> subprocess.CompletedProcess[str]:
    return _run(auth_status_argv(), timeout)


def start_login() -> subprocess.Popen[bytes]:
    """Its output holds a one-time sign-in link, so it goes nowhere. It stays in this process group: a Ctrl+C in
    the terminal running the server stops it too."""
    return subprocess.Popen(
        auth_login_argv(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=workdir(),
        env=env(),
    )


def advisor_turn(
    *, prompt: str, context: Path, session_id: str, create: bool, version: str | None, timeout: float = 180
) -> tuple[int, str]:
    """The return code and the reply, or on a failure what claude said about it."""
    argv = advisor_argv(prompt=prompt, context=context, session_id=session_id, create=create, version=version)
    r = _run(argv, timeout)
    return r.returncode, (r.stdout if r.returncode == 0 else (r.stderr or r.stdout)).strip()
