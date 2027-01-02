"""ai-fact — runner.

Runs ONE installed playbook or workflow via `claude -p`, headless. Reads
runs/<slug>.json in the data dir (the run-spec the browser wrote at install: model,
allowed tools, prompt, skill path) plus the installed SKILL.md, runs Claude restricted
to read-only-ish tools, and appends one line to ~/.ai-fact/runs.jsonl.

Called two ways:
  - by launchd on a schedule:   ai-fact run <slug>
  - by the server "Run now":     ai-fact run <slug> [TICKET_KEY]

The run-spec is generated in the browser, so this file never regenerates skill
text — it just executes. `claude` runs restricted + dontAsk with an explicit
allow-list, so a scheduled run cannot post to Slack or write prod.
"""

import datetime
import io
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, NoReturn

from ai_fact import claude, memory, paths


def own_log(slug: str, key: str = "") -> Path | None:
    """Send this run's output to its log (the UI tails it), whoever started the run. Run by hand in a terminal, it
    prints there instead and returns the log, which then gets only the run's start and end lines (mark())."""
    if sys.stdout.isatty():
        return paths.log_file(slug, key)
    paths.logs_dir().mkdir(parents=True, exist_ok=True)
    fd = os.open(paths.log_file(slug, key), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    os.dup2(fd, 1)
    os.dup2(fd, 2)
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)
    os.environ["PYTHONUNBUFFERED"] = "1"  # the orchestrator's step lines land as they happen
    return None


def mark(log: Path | None, text: str) -> None:
    """Add a terminal run's first or last line to its log (own_log): between the two the run reads as going there
    (latest_run), so the server and a move start no second run of the ticket."""
    if log:
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a") as f:
            f.write(text)


def show(line: str) -> dict[str, Any] | None:
    """Print one stream-json event as a readable log line. Returns the event, or None if not JSON."""
    try:
        ev = json.loads(line)
    except ValueError:
        ev = None
    if not isinstance(ev, dict):
        print(line, end="")
        return None
    content = (ev.get("message") or {}).get("content")
    for c in content if isinstance(content, list) else []:
        if c.get("type") == "text" and c.get("text", "").strip():
            print(c["text"].strip())
        elif c.get("type") == "tool_use":
            print(f"→ {c.get('name')} {json.dumps(c.get('input'))[:300]}")
        elif c.get("type") == "tool_result":
            body = c.get("content")
            if isinstance(body, list):
                body = " ".join(x.get("text", "") for x in body if isinstance(x, dict))
            print(f"  ← {(str(body or '').strip().splitlines() or [''])[0][:200]}")
    return ev


def latest_run(slug: str, key: str = "") -> tuple[str, bool | None]:
    """The newest run in logs/<slug>.log (for key, if given) and whether it is still going:
    True / False, or None when the log has no run markers. A run with no end line is going while
    its runner's pid is alive. ponytail: a reused pid reads as alive; compare start times if that bites.
    ponytail: reads the whole log on every poll; read only its tail once a log passes ~50 MB."""
    lf = paths.log_file(slug, key)
    if key and not lf.exists():
        lf = paths.log_file(slug)  # a ticket run from before tickets had their own log
    text = lf.read_text(errors="replace") if lf.exists() else ""
    runs = [r for r in re.split(r"(?m)^(?==== run )", text) if r.startswith("=== run ")]
    pick = [r for r in runs if not key or r.split(" ", 4)[3] == key]
    if not pick:
        return ("" if key else text), None
    block = pick[-1]
    if re.search(r"(?m)^=== end: \S+ ===$", block):
        return block, False
    m = re.match(r"=== run \S+ \S+ \S+ pid=(\d+)", block)
    if not m:
        return block, None  # a marker from before pids were logged: can't tell
    try:
        os.kill(int(m.group(1)), 0)
    except ProcessLookupError:
        return block, False  # the runner died without printing its end line
    except PermissionError:
        pass
    return block, True


def end(status: str, code: int, term_log: Path | None = None) -> NoReturn:
    """Last log line of a run; the UI stops tailing when it sees it. A run in a terminal adds it to its log too."""
    print(f"=== end: {status} ===")
    mark(term_log, f"=== end: {status} ===\n")
    sys.exit(code)


def run_ai_fact(*args: str) -> int:
    """Run another ai-fact command in this same Python, sharing this run's log. `-m` puts the cwd first on
    sys.path, so the child runs in the data dir, where no file can shadow a module it imports."""
    return subprocess.run([sys.executable, "-m", "ai_fact", *args], cwd=paths.data_dir()).returncode


def main(argv: list[str] | None = None) -> NoReturn:
    args = sys.argv[1:] if argv is None else argv
    if len(args) < 1:
        print("usage: ai-fact run <slug> [TICKET_KEY]")
        sys.exit(2)
    slug = args[0]
    key = args[1] if len(args) > 1 else ""
    if key and latest_run(slug, key)[1]:  # `ai-fact run` from a terminal skips the server's check: refuse here too
        sys.exit(f"{key} is already running in {slug}")
    try:  # discovery / pruning already going (a click, then the schedule): skip, keep its log clean
        if json.loads(paths.run_spec(slug).read_text()).get("kind") == "pipeline" and latest_run(slug)[1]:
            sys.exit(0)
    except (OSError, ValueError):
        pass
    term_log = own_log(slug, key)
    # one marker line per run: the UI shows the log from the latest marker (for this key)
    at = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    marker = f"=== run {slug} {key or '-'} {at} pid={os.getpid()} ==="
    print(marker)
    # ponytail: two terminal runs of one ticket started in the same instant both pass the already-running check and
    # both run. If that bites, hold runs.starting() from that check to this line in a terminal only: a run start_run
    # spawns writes to a file, never a terminal, so it never waits on the lock its parent holds.
    mark(term_log, f"{marker}\n(run in a terminal: its output is there, not in this log)\n")

    spec_file = paths.run_spec(slug)
    if not spec_file.exists():
        print(f"no run-spec for {slug} — install it from the UI first")
        end("failed", 2, term_log)
    spec = json.loads(spec_file.read_text())

    # a workflow with a structured plan runs as a TEAM — hand off to the orchestrator
    # (each step its own claude session); playbooks + legacy specs stay single-session
    if spec.get("kind") == "workflow" and spec.get("steps"):
        rc = run_ai_fact("orchestrate", slug, *([key] if key else []))
        # stopped = failed or a human gate; the lines above say which
        end("done" if rc == 0 else "stopped", rc, term_log)

    if spec.get("kind") == "pipeline":  # discover / prune: the playbooks job does it, there's no SKILL.md
        rc = run_ai_fact("playbooks", str(spec.get("job", "")))
        end("done" if rc == 0 else "failed", rc, term_log)

    sp = Path(os.path.expanduser(spec["skillPath"])).resolve()
    skills_root = paths.skills_dir().resolve()
    try:
        sp.relative_to(skills_root)  # refuse reading anything outside ~/.claude/skills
    except ValueError:
        print(f"refusing skillPath outside {skills_root}: {sp}")
        end("failed", 2, term_log)
    skill = sp.read_text()
    prompt = spec.get("prompt", "Follow the skill.")
    if key:
        prompt = prompt.replace("KEY", key)
    ctx = os.environ.pop(paths.CONTEXT_ENV, "")  # free text from the UI's "Run it on" box
    if ctx:
        prompt += f"\n\nRun it on: {ctx}"
    try:  # warm start: preload this job's last 7 days of memory
        pre = memory.recent_context(spec.get("agent", slug), prompt)
        if pre:
            prompt = pre + prompt
    except Exception:
        pass

    started = datetime.datetime.now().astimezone()
    ts = started.isoformat(timespec="seconds")
    out, err, failed, session = "", "", False, None
    try:
        p = claude.start_playbook(
            model=str(spec.get("model", "opus")), tools=spec.get("tools") or [], skill=skill, prompt=prompt
        )
        timer = threading.Timer(spec.get("timeout", 1800), p.kill)
        timer.start()
        raw = []
        assert p.stdout is not None  # stdout=PIPE
        for line in p.stdout:
            ev = show(line)
            if ev is None:
                raw.append(line)
                continue
            if session is None and isinstance(ev.get("session_id"), str):  # the first event naming it
                session = ev["session_id"]
            if ev.get("type") == "result":
                out, failed = ev.get("result") or "", bool(ev.get("is_error"))
        p.wait()
        timer.cancel()
        err = "timed out" if p.returncode == -9 else "".join(raw[-50:])  # -9: killed by the timer
        status = "done" if p.returncode == 0 and not failed else "failed"
    except FileNotFoundError:
        status, err = "failed", "claude CLI not found — install Claude Code"
    except Exception as e:
        status, err = "failed", str(e)

    rec = {"slug": slug, "key": key, "status": status, "at": ts, "kind": spec.get("kind", "playbook")}
    if session:  # the Claude session the run saved
        rec["session"] = session
    with open(paths.runs_log(), "a") as f:
        f.write(json.dumps(rec) + "\n")

    paths.logs_dir().mkdir(parents=True, exist_ok=True)
    stamp = ts.replace(":", "").replace("-", "")
    paths.report_file(slug, stamp).write_text(out or err or "(no output)")

    # remember the full input AND output so later runs can recall everything
    try:
        who = spec.get("agent", slug)
        meta = {"slug": slug, "key": key, "status": status, "runkind": spec.get("kind", "playbook")}
        memory.remember(who, prompt, meta, kind="input")
        memory.remember(who, out or err or f"ran {slug} ({status})", meta, kind="output")
        # a playbook's report also goes into the system-wide index (searchable by any agent)
        if spec.get("kind") == "playbook" and out:
            memory.remember("__system__", out, {"source": slug, "ref": ""}, kind="index")
    except Exception:
        pass

    if status != "done" and err:
        print(err)
    end(status, 0 if status == "done" else 1, term_log)
