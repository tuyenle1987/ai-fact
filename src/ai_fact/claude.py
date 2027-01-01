"""The one place that builds and runs `claude` commands.

Each kind of call keeps its exact flags. Every one runs with cwd = the data dir (so an agent's
--resume finds the session it made) and with the data dir's bin/ first on PATH, so the
`ai-fact ...` commands a prompt tells an agent to run are the ones installed with this app.
Callers keep their own streaming, timeouts and error handling.
"""

import json
import os
import shlex
import subprocess
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from ai_fact import paths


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
        tmp = shim / f".ai-fact.{os.getpid()}"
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
    persona: str | None = None,
    fork: bool = False,
) -> list[str]:
    """One workflow step or meeting turn in an agent's own session: made with --session-id the first time,
    else --resume'd. fork resumes a copy that is never saved, so the agent's own session stays as it was."""
    argv = [paths.claude_bin(), "-p", "--model", model, *(["--effort", effort] if effort else [])]
    argv += ["--restricted", "--tools", "Bash", "--permission-mode", "dontAsk"]
    allowed = safe_tools(tools)
    if allowed:
        argv += ["--allowedTools", *allowed]
    if create:
        argv += ["--session-id", session_id]
        if persona is not None:
            argv += ["--append-system-prompt", persona]  # persona only on creation
    else:
        argv += ["--resume", session_id, *(["--fork-session", "--no-session-persistence"] if fork else [])]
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
    """An agent answering a question from its memory (the page's click-to-ask)."""
    return [paths.claude_bin(), "-p", "--model", "opus", prompt]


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
