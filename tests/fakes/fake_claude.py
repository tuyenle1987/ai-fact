#!/usr/bin/env python3
"""A fake `claude` for tests and UI runs: answers every kind of call ai-fact makes, and records each one.

FAKE_CLAUDE_MODE picks how it behaves:
  (unset)  answer like Claude: a workflow step, meeting turn or question gets a short reply naming
           its session ("... done. LOOKS GOOD"); a job with --json-schema gets an answer fit to its
           schema (groups, cases, verdicts, proposals, the note-taker's changes and facts); a job without one
           gets a board's summary, a SKILL.md or a plan; a watcher run streams events, each naming its new
           session, saves its turn to that session and ends with a result; /usage gets meters.
  echo     print each argument on its own line, to check the exact flags of a call
  fail     print "error: session gone" to stderr and exit 1
FAKE_SLEEP         seconds a reply takes (default 6, so the page shows workers moving); tests use 0
FAKE_DECISION      what the decider at a task's end answers: the JSON it gives as its structured output
                   (default {"decision": "done", ...}), or "fail": an error on stderr, exit 1 and no answer
FAKE_DECIDER_SLEEP seconds the decider takes before it answers (default 0)
FAKE_DECIDER_BARRIER a folder: each decider call adds a file to it and answers once two have (at most 5s),
                   so two tasks decide at the same moment
FAKE_SUMMARY       what a call summarizing a task's board answers (default SUMMARY), or "fail": an error on
                   stderr, exit 1 and no answer; FAKE_SUMMARY_SLEEP seconds it takes first (default 0)
FAKE_CLAUDE_LOG    append one JSON line per call: argv, stdin, cwd, PATH, and appended: what its
                   --append-system-prompt-file held as the call began (None without one). A call whose file is
                   missing logs None, then exits 1 before it does anything else, as claude does
FAKE_CLAUDE_STATE  folder for what lasts between calls (default: .fake-claude in the cwd), such as
                   sessions/<id>.jsonl: one line per turn a call saved to that session
FAKE_CLAUDE_VERSION   what `claude --version` prints (default "2.1.0 (Claude Code)")
FAKE_CLAUDE_OPTIONS   a JSON object of options and the Claude Code version each came in, such as {"--restricted":
                      "2.1.248"}: a call with one newer than FAKE_CLAUDE_VERSION is logged, then prints "error:
                      unknown option '<option>'" on stderr and exits 1, as Claude Code does with an option it does not
                      know. Unset, it knows every option
FAKE_CLAUDE_AUTH      what `claude auth status --json` prints (default {"loggedIn": true}), and
FAKE_CLAUDE_AUTH_EXIT its exit code (default 0); FAKE_CLAUDE_AUTH_SLEEP seconds it takes (default 0).
                      Once a `claude auth login` has signed in, it prints {"loggedIn": true} instead.
FAKE_CLAUDE_LOGIN     `claude auth login`: it writes its pid to login.pid in the state folder and prints a sign-in
                      link, as the real one does, then waits this many seconds for the browser (default 30), signs
                      in and exits 0; "fail" exits 1 at once
"""

import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any

PLAYBOOK_WORKER = "You are an AI agent doing real work"
BOARD_SUMMARY = "You summarize a task's board"  # how a board summary call's system prompt starts
SUMMARY = "The team worked the task."  # what that call answers unless FAKE_SUMMARY says otherwise
VERSION = "2.1.0 (Claude Code)"  # what --version prints unless FAKE_CLAUDE_VERSION says otherwise
SIGN_IN_LINK = "https://claude.ai/oauth/authorize?code=FAKE-SIGN-IN-LINK"  # a one-time link: tests check none leaks
SKILL_MD = "```\n---\nname: whatever\ndescription: Use when shipping a fix\n---\n## Steps\n1. Airflow\n```"
PLAN = "1. trigger the Airflow DAG"
USAGE_TEXT = (
    "You are currently using your subscription to power your Claude Code usage\n\n"
    "Current session: 17% used · 2h 7m of 5h · resets Dec 31 at 4:30am (UTC)\n"
    "Current week (all models): 22% used · day 3 of 7 · resets Jan 4, 2027 at 10pm (UTC)\n"
)
NOTE_TAKER = {
    "changes": [
        {
            "playbook": "read-the-run-log-first",
            "description": "Use when a ticket run fails and the cause is not clear",
            "rules": "- read the run log before the code\n- name the failing step in the ticket comment",
            "reason": "triager and developer both found the cause in the run log",
        }
    ],
    "facts": [{"text": "the run log names the step that failed", "space": "ci", "topic": "run-logs"}],
}


def flag(argv: list[str], name: str) -> str | None:
    """The value after the last `name` in argv."""
    idx = [i for i, a in enumerate(argv) if a == name]
    return argv[idx[-1] + 1] if idx and idx[-1] + 1 < len(argv) else None


def values(argv: list[str], name: str) -> list[str]:
    return [argv[i + 1] for i, a in enumerate(argv) if a == name and i + 1 < len(argv)]


def numbers(version: str) -> tuple[int, ...]:
    """The numbers a version starts with, to compare them: "2.1.266 (Claude Code)" gives (2, 1, 266)."""
    m = re.match(r"\d+(?:\.\d+)*", version)
    return tuple(int(n) for n in m[0].split(".")) if m else ()


def unknown_option(argv: list[str]) -> str | None:
    """The first option in argv that FAKE_CLAUDE_OPTIONS says came after the version this fake reports."""
    since = json.loads(os.environ.get("FAKE_CLAUDE_OPTIONS") or "{}")
    mine = numbers(os.environ.get("FAKE_CLAUDE_VERSION", VERSION))
    return next((a for a in argv if a in since and numbers(since[a]) > mine), None)


def bump(counter: str) -> int:
    """How many times this counter was bumped before, counting this call."""
    d = Path(os.environ.get("FAKE_CLAUDE_STATE") or Path.cwd() / ".fake-claude")
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{counter}.count"
    n = int(f.read_text()) + 1 if f.exists() else 1
    f.write_text(str(n))
    return n


def save_turn(argv: list[str], sid: str, prompt: str) -> None:
    """A turn goes into its session's file, a forked one into a new session's, and none with
    --no-session-persistence: so a test sees what a call would have added to an agent's session."""
    if "--no-session-persistence" in argv:
        return
    d = Path(os.environ.get("FAKE_CLAUDE_STATE") or Path.cwd() / ".fake-claude") / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    with open(d / f"{uuid.uuid4() if '--fork-session' in argv else sid}.jsonl", "a") as f:
        f.write(json.dumps({"prompt": prompt}) + "\n")


def answer(schema: dict[str, Any], prompt: str) -> dict[str, Any]:
    """What the old in-process fakes answered, worked out from the prompt instead of a test's globals."""
    need = set(schema.get("required") or [])
    if "changes" in need:  # the note-taker after a team meeting
        return NOTE_TAKER
    if "groups" in need:  # discovery: every pushback is one recurring cause, the first question a one-off
        found = re.findall(r"(?m)^\[([^\]]+)\] \S+ session \S+ \((corrected|asked)\)", prompt)
        corrected = [i for i, kind in found if kind == "corrected"]
        asked = [i for i, kind in found if kind == "asked"][:1]
        return {
            "groups": [
                {"name": "Use Airflow not cron", "kind": "playbook", "stuck": "uses cron", "ids": corrected},
                {"name": "One off", "kind": "playbook", "stuck": "seen once", "ids": asked},
            ]
        }
    if "cases" in need:
        return {"cases": [{"request": f"ship it {i}", "must": "trigger the Airflow DAG"} for i in range(4)]}
    if "results" in need:  # the judge: the first verdict on case 1 fails, so a draft gets one patch
        first = bump("verdicts") == 1
        return {"results": [{"pass": not (first and i == 0), "why": "ok"} for i in range(prompt.count("\nCase "))]}
    if "proposals" in need:  # pruning: delete each of ours, and one other skill the filter must drop
        ours = re.findall(r"(?m)^### (\S+) \(used", prompt)
        section = prompt.split("Other installed skills:", 1)[-1].split("\n\nPropose", 1)[0]
        others = re.findall(r"(?m)^- ([^:\n]+):", section)
        return {
            "proposals": [{"action": "delete", "targets": [s], "reason": "unused"} for s in ours]
            + [{"action": "delete", "targets": [o], "reason": "not ours"} for o in others[:1]]
        }
    return {}


def state_dir() -> Path:
    return Path(os.environ.get("FAKE_CLAUDE_STATE") or Path.cwd() / ".fake-claude")


def sign_in() -> int:
    """`claude auth login`: the real one opens the browser and waits for its callback. This one waits, then signs in."""
    d = state_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "login.pid").write_text(str(os.getpid()))
    print(f"Opening browser to sign in…\n{SIGN_IN_LINK}", flush=True)
    print(SIGN_IN_LINK, file=sys.stderr, flush=True)
    wait = os.environ.get("FAKE_CLAUDE_LOGIN", "30")
    if wait == "fail":
        return 1
    time.sleep(float(wait))
    (d / "signed-in").write_text("")
    return 0


def emit(event: dict[str, Any]) -> None:
    print(json.dumps(event), flush=True)


def delta(d: dict[str, Any]) -> None:
    emit({"type": "stream_event", "event": {"type": "content_block_delta", "delta": d}})


def main() -> int:
    argv = sys.argv[1:]
    mode = os.environ.get("FAKE_CLAUDE_MODE", "")
    pause = float(os.environ.get("FAKE_SLEEP", "6"))
    schema = flag(argv, "--json-schema")
    out_format = flag(argv, "--output-format")
    on_stdin = schema is not None or "--include-partial-messages" in argv or out_format == "json"
    prompt = sys.stdin.read() if on_stdin and mode == "" else None
    context = flag(argv, "--append-system-prompt-file")
    appended = Path(context).read_text() if context and os.path.exists(context) else None  # read as the call starts
    log = os.environ.get("FAKE_CLAUDE_LOG")
    if log:
        with open(log, "a") as f:
            rec = {"argv": argv, "stdin": prompt, "cwd": os.getcwd(), "path": os.environ.get("PATH", "")}
            f.write(json.dumps({**rec, "appended": appended}) + "\n")
    refused = unknown_option(argv)
    if refused:
        print(f"error: unknown option '{refused}'", file=sys.stderr)
        return 1
    if context and appended is None:  # as Claude Code 2.1.358 does, on --session-id and --resume alike
        print(f"Error: Append system prompt file not found: {context}", file=sys.stderr)
        return 1

    if mode == "echo":
        for a in argv:
            print(a)
        return 0
    if mode == "fail":
        print("error: session gone", file=sys.stderr)
        return 1
    if argv == ["--version"]:
        print(os.environ.get("FAKE_CLAUDE_VERSION", VERSION))
        return 0
    if argv[:2] == ["auth", "status"]:
        time.sleep(float(os.environ.get("FAKE_CLAUDE_AUTH_SLEEP", "0")))
        if (state_dir() / "signed-in").exists():
            print('{"loggedIn": true}')
            return 0
        print(os.environ.get("FAKE_CLAUDE_AUTH", '{"loggedIn": true}'))
        return int(os.environ.get("FAKE_CLAUDE_AUTH_EXIT", "0"))
    if argv[:2] == ["auth", "login"]:
        return sign_in()

    if schema is not None:  # discovery, pruning, the note-taker: Claude's stream format, one structured answer
        time.sleep(min(pause, 1))
        if "decision" in (json.loads(schema).get("required") or []):  # the decider at a task's end
            time.sleep(float(os.environ.get("FAKE_DECIDER_SLEEP") or 0))
            barrier = os.environ.get("FAKE_DECIDER_BARRIER")
            if barrier:
                Path(barrier, str(os.getpid())).touch()
                for _ in range(500):
                    if len(os.listdir(barrier)) >= 2:
                        break
                    time.sleep(0.01)
            said = os.environ.get("FAKE_DECISION") or json.dumps({"decision": "done", "why": "nothing is left to do"})
            if said == "fail":
                print("error: overloaded", file=sys.stderr)
                return 1
            ans = json.loads(said)
            emit({"type": "result", "is_error": False, "total_cost_usd": 0, "structured_output": ans})
            return 0
        ans = answer(json.loads(schema), prompt or "")
        delta({"type": "input_json_delta", "partial_json": json.dumps(ans)})
        emit({"type": "result", "is_error": False, "total_cost_usd": 0, "structured_output": ans})
        return 0
    if "--include-partial-messages" in argv:  # a job's text answer: a board's summary, a plan, or a SKILL.md
        systems = values(argv, "--system-prompt")
        if any(v.startswith(BOARD_SUMMARY) for v in systems):
            time.sleep(float(os.environ.get("FAKE_SUMMARY_SLEEP") or 0))
            text = os.environ.get("FAKE_SUMMARY") or SUMMARY
            if text == "fail":
                print("error: overloaded", file=sys.stderr)
                return 1
        else:
            text = PLAN if any(v.startswith(PLAYBOOK_WORKER) for v in systems) else SKILL_MD
        for ln in text.split("\n"):
            delta({"type": "text_delta", "text": ln + "\n"})
        emit({"type": "result", "is_error": False, "total_cost_usd": 0, "result": text})
        return 0
    if out_format == "json":  # Claude Code's /usage, read for the page's meters
        emit(
            {"type": "result", "is_error": False, "result": USAGE_TEXT if (prompt or "").strip() == "/usage" else "ok"}
        )
        return 0

    last = argv[-1] if argv else ""
    if out_format == "stream-json":  # a watcher run: what it did, step by step, then its report, in a new session
        sid = str(uuid.uuid4())
        save_turn(argv, sid, last)
        emit({"type": "system", "subtype": "init", "session_id": sid})
        reading = {"content": [{"type": "text", "text": "Reading the sources."}]}
        emit({"type": "assistant", "message": reading, "session_id": sid})
        tool = {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]}
        emit({"type": "assistant", "message": tool, "session_id": sid})
        listed = {"content": [{"type": "tool_result", "content": "a.txt\nb.txt"}]}
        emit({"type": "user", "message": listed, "session_id": sid})
        time.sleep(pause)
        emit({"type": "result", "is_error": False, "result": f"fake report on: {last[:60]}", "session_id": sid})
        return 0

    sid = flag(argv, "--session-id") if "--session-id" in argv else flag(argv, "--resume")
    if sid:
        save_turn(argv, sid, last)
    print(f"fake reply (session {sid or ''}) to: {last[:60]}", flush=True)
    time.sleep(pause)
    print("done. LOOKS GOOD")
    return 0


if __name__ == "__main__":
    sys.exit(main())
