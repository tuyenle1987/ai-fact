"""Run a workflow as a TEAM: each step is its OWN `claude -p` session (that step's
agent, with that agent's persona + tools), handing its result down the line to the
next agent. Handles the loop (review -> fix -> review, capped) and stops at a human
step or a gate. Reads the structured plan written by the UI into runs/<slug>.json.

Usage: ai-fact orchestrate <slug> [TICKET_KEY]

This is what makes "each agent is its own session" literally true — distinct from
the runner, which runs one session for a whole playbook.
"""

import contextlib
import datetime
import fcntl
import json
import os
import re
import subprocess
import sys
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any, NoReturn

from ai_fact import board, claude, memory, paths, playbooks, taskstats

Step = dict[str, Any]


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


@contextlib.contextmanager
def keep_going(what: str) -> Iterator[None]:
    """The board and the numbers never stop a run or its meeting: a failure there is one printed line."""
    try:
        yield
    except Exception as e:
        print(f"(could not {what}: {e})", flush=True)


def progress(slug: str, key: str, n: int, who: str, status: str = "running", **extra: Any) -> None:
    """One line of runs/progress.jsonl, marked as the orchestrator's: a task's numbers come only from these."""
    f = paths.progress_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    line = {"slug": slug, "key": key, "step": n, "who": who, "status": status, "at": now(), "from": "orchestrator"}
    with open(f, "a") as fh:
        fh.write(json.dumps(line | extra) + "\n")


def remember(agent: str, text: str, kind: str, slug: str, key: str) -> None:
    with contextlib.suppress(Exception):
        memory.remember(agent, text, {"slug": slug, "key": key}, kind=kind)


def _sessions() -> dict[str, str]:
    try:
        m: dict[str, str] = json.loads(paths.sessions_file().read_text())
        return m
    except Exception:
        return {}


def _set_session(agent: str, sid: str) -> None:
    """Record one agent's session id. Locked re-read + atomic swap: tasks adding agents at once keep every id."""
    sessions = paths.sessions_file()
    try:
        sessions.parent.mkdir(parents=True, exist_ok=True)
        with open(sessions.with_suffix(".lock"), "a") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            m = _sessions()
            m[agent] = sid
            tmp = sessions.with_suffix(".tmp")
            tmp.write_text(json.dumps(m, indent=2))
            os.replace(tmp, sessions)
    except Exception:
        pass


@contextlib.contextmanager
def agent_free(agent: str, slug: str, key: str, n: int, status: str = "running") -> Iterator[None]:
    """An agent is ONE Claude session, so it does one step at a time. Two sessions resuming it at once fork
    its history, so a task whose agent is busy waits here. ponytail: flock per agent on this machine, no fair queue."""
    locks = paths.locks_dir()
    locks.mkdir(parents=True, exist_ok=True)
    with open(locks / f"{re.sub(r'[^A-Za-z0-9_-]', '_', agent)}.lock", "a+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            f.seek(0)
            print(f"(waiting: {agent} is busy on {f.read().strip() or 'another task'})", flush=True)
            progress(slug, key, n, agent, "waiting")
            fcntl.flock(f, fcntl.LOCK_EX)
            progress(slug, key, n, agent, status)
        f.seek(0)
        f.truncate()
        f.write(key or slug)  # who has it, for the next task that has to wait
        f.flush()
        yield


def _claude(step: Step, prompt: str, sid: str, create: bool, fork: bool = False) -> tuple[int, str]:
    """Create (--session-id) the agent's session the first time, else --resume it. fork: resume a copy
    that is never saved, so the agent's own session stays as it was."""
    persona = None
    af = step.get("agentFile")
    if create and af:
        p = Path(os.path.expanduser(af))
        if p.exists():
            persona = p.read_text()
    return claude.agent_turn(
        prompt=prompt,
        model=step.get("model", "opus"),
        effort=step.get("effort", "medium"),  # agent's effort = its hair length in the UI; "" = its model has none
        tools=step.get("tools") or [],
        session_id=sid,
        create=create,
        persona=persona,
        fork=fork,
        timeout=step.get("timeout", 1800),
    )


def run_step(step: Step, key: str, context: str, rules: Sequence[str] = (), post: str = "") -> str:
    """One agent = one PERSISTENT, GLOBAL claude session (resumed every time it acts,
    across tasks), warm-started with its recent memory and the rules a person approved from
    this workflow's meetings. Falls back to a fresh session if a resume fails. `post` is the
    command that posts to its task's board as this step: the one board command it may run."""
    agent = step.get("name") or "agent"
    pre = ""
    with contextlib.suppress(Exception):
        pre = memory.recent_context(agent, step.get("do", ""))  # preload last 7 days + relevant
    prompt = (
        f"You are {agent}. Ticket: {key or '(none)'}.\n\n"
        + (pre or "")
        + (
            "Rules your team learned on earlier runs of this workflow (a person approved each one):\n"
            + "\n".join(rules)
            + "\n\n"
            if rules
            else ""
        )
        + f"Context handed to you so far:\n{context or '(you are first)'}\n\n"
        + f"Your step: {step.get('do')}\n"
        + (
            "To tell the next agents something (a finding, a must-fix list, a PR link), post it to the task's "
            f'board: {post} "<text>"\n'
            if post
            else ""
        )
        + "Do it, then end with a one-line summary for the next agent. If you hit a gate "
        "(billing or payments, a P1 incident, a design change, any prod write, or anything you're unsure of), "
        "STOP and reply starting with 'NEEDS YOU:'."
    )
    if post:  # a copy: the run spec's step is reused by every round of a loop
        step = {**step, "tools": [*(step.get("tools") or []), f"Bash({post} *)"]}
    return ask(step, prompt)


def ask(step: Step, prompt: str, meeting: bool = False) -> str:
    """One prompt to the step's agent in its own persistent session: made the first time, and a failed resume
    starts it a fresh one. A meeting turn talks to a copy that is never saved (only an approved playbook change
    may reach the agent's next tickets), and a failed one says nothing. The caller holds agent_free."""
    agent = step.get("name") or "agent"
    sid = _sessions().get(agent)
    if meeting:
        try:
            rc, out = _claude(step, prompt, sid, False, fork=True) if sid else (1, "")
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return ""
        return out if rc == 0 else ""
    create = not sid
    if not sid:
        sid = str(uuid.uuid4())
        _set_session(agent, sid)
    try:
        rc, out = _claude(step, prompt, sid, create)
        if (not create) and rc != 0:  # resume failed -> start the agent a fresh session
            sid = str(uuid.uuid4())
            _set_session(agent, sid)
            rc, out = _claude(step, prompt, sid, True)
        return out or "(no output)"
    except FileNotFoundError:
        return "NEEDS YOU: claude CLI not found"
    except subprocess.TimeoutExpired:
        return "NEEDS YOU: step timed out"


SIDE_QUESTION = (
    "This is a side question from the person watching you work. You are a copy of your session, and the real one "
    "may still be working: a command that shows no result yet is still running there, not lost. Answer briefly "
    "from what you already know, including any task you are in the middle of. Do not continue the task. "
    "No tools are available here.\n\n"
    "Question: {q}"
)


def side_question(agent: str, q: str) -> str | None:
    """A question from the page to a copy of the agent's session, like Claude Code's /btw. No agent_free: a step
    running in that session goes on, and nothing waits for it. None when the agent has no session yet, or the copy
    fails, says nothing or times out."""
    sid = _sessions().get(agent)
    if not sid:
        return None
    try:
        rc, out = claude.side_question(SIDE_QUESTION.format(q=q), session_id=sid)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return out if rc == 0 and out else None


MEETING = (
    "Team meeting: the {slug} run on {key} has finished its agent steps, and its agents ({names}) meet in the square.\n\n"
    "What each step did (the end of its reply):\n{run}\n\n"
    "What the team posted on the board:\n{board}\n\nThis task's numbers:\n{numbers}\n\n"
    "What the others said:\n{heard}\n\n"
    "Say what this run taught you that should change how the team works next time: at most 3 short "
    "bullets, each a concrete rule this run backs up. Then up to 2 facts worth keeping for later tasks "
    "(a table's size, a slow query, why a step took long), each with where in the run it came from. "
    "Reply 'nothing new' if there is neither."
)
REPLY = (
    "Team meeting, second round: the {slug} run on {key}. Everyone has spoken:\n{heard}\n\n"
    "Answer them in one short line: 'agree', or 'object: <why>' to a point this run doesn't back up, "
    "or one more rule you learned from hearing them."
)


def _quiet(t: str) -> bool:
    return re.sub(r"^[\s'\"*`_•-]+", "", t).lower().startswith("nothing new")


def meeting(steps: Sequence[Step], slug: str, key: str, hist: Sequence[Sequence[Any]], rounds: int = 0) -> None:
    """Once a run's agents are done, they meet in the square: each says what the run taught it, hearing the ones
    before it, then each answers everyone once. A note-taker turns that into playbook changes that wait in
    Playbooks for a person, and facts kept at once: nothing is written to a playbook here, and nothing said stays
    in an agent's session. The outcome goes on the task's board."""
    agents = list(dict.fromkeys(s["name"] for s in steps if s.get("who") != "human" and s.get("name")))
    if not agents:
        return
    n, said = len(steps) + 1, list[list[str]]()
    run = "\n".join(f"step {k} [{w}]: {o[-300:]}" for k, w, o in hist) or "(no step output)"  # its end: the summary
    posted, numbers = "(nothing posted)", "(not measured)"
    with keep_going("read the board"):  # this task's posts; step replies are in the step record already
        posted = board.render([p for p in taskstats.posts(slug, key) if p.get("kind") != "step"]) or posted
    with keep_going("measure this task"):
        numbers = taskstats.describe(taskstats.measure(slug, key, rounds, until=now()), taskstats.typical(slug))
    print("\n=== team meeting in the square ===", flush=True)
    for rnd in (1, 2):
        if rnd == 2 and (len(agents) < 2 or all(_quiet(t) for _, t in said)):
            break
        everyone = list(said)  # what the second round answers
        for a in agents:
            heard = "\n".join(f"- {w}: {t}" for w, t in (said if rnd == 1 else everyone)) or "(you speak first)"
            prompt = (MEETING if rnd == 1 else REPLY).format(
                slug=slug,
                key=key or "(no ticket)",
                names=", ".join(agents),
                run=run,
                heard=heard,
                board=posted,
                numbers=numbers,
            )
            last = {"by": said[-1][0], "said": said[-1][1][:200]} if said else {}  # the square shows it while a talks
            with agent_free(a, slug, key, n, "meeting"):
                progress(slug, key, n, a, "meeting", rounds=rounds, **last)
                note = ask(next(s for s in steps if s.get("name") == a), prompt, meeting=True).strip()
            if note:  # a turn that failed says nothing
                said.append([a, note[:1500] if rnd == 1 else "(answering everyone) " + note[:500]])
                print(f"[{a}] {note}\n", flush=True)
    rows: list[dict[str, Any]] = []
    facts: list[str] = []
    if all(_quiet(t) for _, t in said):
        print("(nothing new: no playbook changes)", flush=True)
    else:
        progress(slug, key, n, "note-taker", "meeting", rounds=rounds, by=said[-1][0], said=said[-1][1][:200])
        try:
            rows, facts = playbooks.meeting_notes(slug, key, said, run, board_text=posted, numbers=numbers)
        except Exception as e:  # its claude call failed or never started: the outcome still goes on the board
            print(f"(the note-taker stopped: {e})", flush=True)
    saved = "".join(f"\n- {f}" for f in facts) or " none"
    outcome = f"This task's numbers:\n{numbers}\nFacts saved:{saved}\nPlaybook changes waiting for your OK: {len(rows)}"
    with keep_going("post to the board"):  # a quiet meeting still posts its numbers
        board.post(slug, key, "meeting", outcome, kind="meeting")


def hold_meeting(steps: Sequence[Step], slug: str, key: str, hist: Sequence[Sequence[Any]], rounds: int = 0) -> None:
    """Once per run, when its agents are done. A meeting that breaks must not fail the run."""
    try:
        meeting(steps, slug, key, hist, rounds)
    except Exception as e:
        print(f"(the team meeting stopped: {e})", flush=True)


def main(argv: list[str] | None = None) -> NoReturn:
    args = sys.argv[1:] if argv is None else argv
    if len(args) < 1:
        print("usage: ai-fact orchestrate <slug> [KEY]")
        sys.exit(2)
    slug = args[0]
    # cleaned as the board, the log and the server read it: a key with no letter or digit is no ticket, so its
    # state file and progress lines are the no-ticket task's, whose board it shares
    key = paths.clean_key(args[1]) if len(args) > 1 else ""
    spec = json.loads(paths.run_spec(slug).read_text())
    steps = spec.get("steps")
    if not steps:
        print("no structured plan in run-spec; use `ai-fact run` for this one")
        sys.exit(2)

    loop = spec.get("loop") or {}
    lf = int(loop["from"]) if loop.get("from") else None
    lt = int(loop["to"]) if loop.get("to") else None
    maxr = int(loop["max"]) if str(loop.get("max") or "").isdigit() else 3
    try:
        rules = playbooks.team_rules(slug)  # what a person approved from this workflow's meetings
    except Exception:
        rules = []

    # resume cursor: if a previous run stopped at a human step, pick up after it
    state_file = paths.run_state(slug, key)
    i, rounds, status, met = 0, 0, "done", False
    outs: dict[int, tuple[Any, ...]] = {}
    hist: list[tuple[Any, ...]] = []
    lost: list[dict[str, Any]] = []  # step replies the board could not take: handed on from here instead
    if state_file.exists():
        try:
            st = json.loads(state_file.read_text())
            i = st.get("i", 0)
            rounds = st.get("rounds", 0)
            # an agent step added since: meet again
            met = st.get("met", False) and all(s.get("who") == "human" for s in steps[i:])
            outs = {int(k): tuple(v) for k, v in (st.get("outs") or {}).items()}
            hist = [tuple(x) for x in st.get("hist") or []]
            print(f"(resuming {slug} {key} at step {i + 1})")
        except Exception:
            pass
        with contextlib.suppress(Exception):
            state_file.unlink()

    def save(at: int, met: bool) -> None:  # the cursor a re-run starts from
        with contextlib.suppress(Exception):
            outs_json = {str(k): list(v) for k, v in outs.items()}
            state_file.write_text(json.dumps({"i": at, "rounds": rounds, "met": met, "hist": hist, "outs": outs_json}))

    while i < len(steps):
        step = steps[i]
        n = i + 1
        who = step.get("name") or step.get("who")
        progress(slug, key, n, who, rounds=rounds)  # with the loop count so far, which the page's numbers read

        if step.get("who") == "human":
            status = "needs-you"
            if not met and all(s.get("who") == "human" for s in steps[i:]):  # only people's steps are left: meet now
                save(i, False)  # killed mid-meeting? the re-run meets again, then stops here
                hold_meeting(steps, slug, key, hist, rounds)
                met = True
            save(i + 1, met)  # re-running continues AFTER you do the human step
            print(f"\nNEEDS YOU at step {n}: {step.get('do')}  (do it, then re-run: ai-fact run {slug} {key})")
            progress(slug, key, n, who, "needs-you", rounds=rounds)
            break

        remember(who, f"[{slug} {key}] step {n}: {step.get('do')}", "input", slug, key)
        with agent_free(step.get("name") or "agent", slug, key, n):  # same name run_step keys the session by
            # if the board cannot be read, the replies this run holds, as the board would show them
            context = board.render([board.entry(w, o, step=k, kind="step") for k, w, o in hist])
            with keep_going("read the board"):  # read once the agent is free: a person may have posted meanwhile
                context = board.render([*board.read(slug, key), *lost])
            # cleaned once, here: the reply also reaches the agent's memory and the meeting's prompts
            out = board.clean(run_step(step, key, context, rules, post=board.post_command(slug, key, n)))
        outs[n] = (who, out)
        hist.append((n, who, out))  # every round of a loop, for the meeting
        lost.append(board.entry(who, out, step=n, kind="step"))
        with keep_going("post to the board"):
            board.post(slug, key, who, out, step=n, kind="step")
            lost.pop()  # on the board now
        remember(who, out, "output", slug, key)
        print(f"\n=== step {n} [{who}] ===\n{out}\n")

        if re.search(r"(?i)\bneeds you\b", out):  # a gate; "needs your review" isn't one
            status = "needs-you"
            progress(slug, key, n, who, "needs-you", rounds=rounds)
            print(f"stopped: {who} raised a gate.")
            break

        if lf and lt and n == lt:
            rounds += 1
            looks_good = any("LOOKS GOOD" in (outs.get(j, ("", ""))[1]).upper() for j in range(lf, lt + 1))
            if (not looks_good) and rounds < maxr:
                print(f"(loop round {rounds}: not clean yet, back to step {lf})")
                i = lf - 1
                continue
        i += 1

    if status == "done" and not met:
        save(len(steps), False)  # killed mid-meeting? the re-run holds only the meeting
        hold_meeting(steps, slug, key, hist, rounds)
        state_file.unlink(missing_ok=True)
    progress(slug, key, len(steps), "done", status, rounds=rounds)
    if status == "done":  # once per finished task: a stop at a person's step is not its end
        with keep_going("save this task's numbers"):
            taskstats.save(slug, key, taskstats.measure(slug, key, rounds), taskstats.life(slug, key)[0]["at"])
    with open(paths.runs_log(), "a") as f:
        f.write(json.dumps({"slug": slug, "key": key, "status": status, "at": now(), "kind": "workflow"}) + "\n")
    print(f"\nworkflow {slug} on {key or '(no ticket)'}: {status}")
    sys.exit(0 if status == "done" else 1)
