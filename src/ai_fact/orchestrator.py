"""Run a workflow as a TEAM: each step is its OWN `claude -p` session (that step's
agent, with that agent's persona + tools), handing its result down the line to the
next agent. Handles the loop (review -> fix -> review, capped) and stops at a human
step or a gate. Reads the structured plan written by the UI into runs/<slug>.json.
At a task's end, after its team meeting, it is done, or it moves with all it posted to
one of the factories the plan lists under next, which then runs it.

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
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, NoReturn

from ai_fact import board, claude, library, memory, paths, playbooks, runner, taskstats
from ai_fact.services import runs
from ai_fact.services.names import clean_slug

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
    that is never saved, so the agent's own session stays as it was. Its persona goes on every turn, as the file
    is now."""
    persona = None
    af = step.get("agentFile")
    p = Path(os.path.expanduser(af)) if af else None
    if p and paths.exists(p):
        with contextlib.suppress(OSError):  # one it cannot read, such as a folder of that name, is no persona either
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
        version=claude.agent_version(),
        timeout=step.get("timeout", 1800),
    )


def run_step(
    step: Step,
    key: str,
    context: str,
    rules: Sequence[str] = (),
    post: str = "",
    slug: str = "",
    looped: bool = False,
    read: str = "",
) -> str:
    """One agent = one PERSISTENT, GLOBAL claude session (resumed every time it acts, across tasks), warm-started
    with its recent memory, the rules a person approved from this workflow's meetings, and the library's playbooks
    that fit its step, but for `slug`, the workflow's own. Falls back to a fresh session if a resume fails. `post`
    is the command that posts to its task's board as this step: the one board command it may run. `read` reads a
    library playbook as this step: it and the search command are the step's while the library holds a playbook
    other than the workflow's own. looped: the step is in the workflow's review loop, and is told how it ends."""
    agent = step.get("name") or "agent"
    pre = ""
    with contextlib.suppress(Exception):
        pre = memory.recent_context(agent, step.get("do", ""))  # preload last 7 days + relevant
    fits: list[dict[str, str]] = []
    others = False  # the library holds a playbook but the workflow's own: one the step may search for
    with contextlib.suppress(Exception):  # the library is a cache: its failure never stops a step
        do = str(step.get("do") or "")
        fits = library.search(do, 5, exclude=(slug,)) if do.strip() else []
        others = bool(read) and bool(fits or library.search("", 1, exclude=(slug,)))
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
            "Playbooks in your library that may fit this step, best first:\n"
            + "".join(f"- {x['name']} ({x['slug']}): {x['description'][:150]}\n" for x in fits)
            if fits
            else ""
        )
        + (
            "After you read the ticket, search the library in your own words: "
            f"{playbooks.SEARCH_COMMAND} <words>\nIf one fits, read it before you start: {read} <slug>\n"
            if others
            else ""
        )
        + (
            "To tell the next agents something (a finding, a must-fix list, a PR link), post it to the task's "
            f'board: {post} "<text>"\n'
            if post
            else ""
        )
        + (LOOP_LINE if looped else "")
        + "Do it, then end with a one-line summary for the next agent. If you hit a gate "
        "(billing or payments, a P1 incident, a design change, any prod write, or anything you're unsure of), "
        "STOP and reply starting with 'NEEDS YOU:'."
    )
    extra = [f"Bash({post} *)"] if post else []
    if others:  # the two commands the prompt names, and only then
        extra += [f"Bash({playbooks.SEARCH_COMMAND} *)", f"Bash({read} *)"]
    if extra:  # a copy: the run spec's step is reused by every round of a loop
        step = {**step, "tools": [*(step.get("tools") or []), *extra]}
    return ask(step, prompt)


LOOP_LINE = (
    "This step is part of a review loop. The loop ends when a step's very last line is exactly LOOKS GOOD, after "
    "its one-line summary: write that line only when your step is a review that found nothing that must change.\n"
)


def _looks_good(reply: str) -> bool:
    """Whether a reply ends the review loop: its last non-empty line is LOOKS GOOD in any case, once Markdown marks,
    the spaces around it and one trailing . or ! are gone. One quoted, in the middle or in "not LOOKS GOOD" is not."""
    last = next((ln for ln in reversed(reply.splitlines()) if ln.strip()), "")
    bare = re.sub(r"[*_`#>]", "", last).strip()
    return re.sub(r"[.!]$", "", bare).strip().upper() == "LOOKS GOOD"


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
    "{chat}Question: {q}"
)


def side_question(agent: str, q: str, chat: str = "") -> str | None:
    """A question from the page to a copy of the agent's session, like Claude Code's /btw, after chat (the page's
    chat with it so far, or ""). No agent_free: a step running in that session goes on, and nothing waits for it.
    None when the agent has no session yet, or the copy fails, says nothing or times out."""
    sid = _sessions().get(agent)
    if not sid:
        return None
    try:
        rc, out = claude.side_question(SIDE_QUESTION.format(chat=chat, q=q), session_id=sid)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return out if rc == 0 and out else None


MEETING = (
    "Team meeting: the {slug} run on {key} has finished its agent steps, and its agents ({names}) meet in the square.\n\n"
    "The task's board, oldest first (each step's reply and what the team posted):\n{board}\n\n"
    "This task's numbers:\n{numbers}\n\n"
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


def meeting(
    steps: Sequence[Step],
    slug: str,
    key: str,
    hist: Sequence[Sequence[Any]],
    rounds: int = 0,
    lost: Sequence[Mapping[str, Any]] = (),
) -> None:
    """Once a run's agents are done, they meet in the square: each says what the run taught it, hearing the ones
    before it, then each answers everyone once. A note-taker turns that into playbook changes that wait in
    Playbooks for a person, and facts kept at once: nothing is written to a playbook here, and nothing said stays
    in an agent's session. All of them read the board as a step does, lost (replies it could not take) last. The
    outcome goes on the task's board."""
    agents = list(dict.fromkeys(s["name"] for s in steps if s.get("who") != "human" and s.get("name")))
    if not agents:
        return
    n, said = len(steps) + 1, list[list[str]]()
    run = "\n".join(f"step {k} [{w}]: {o[-300:]}" for k, w, o in hist) or "(no step output)"  # its end: the summary
    # if the board cannot be read, the replies this run holds, as the board would show them
    posted = board.render([board.entry(w, o, step=k, kind="step") for k, w, o in hist]) or "(nothing posted)"
    numbers = "(not measured)"
    with keep_going("read the board"):
        posted = board.prompt_text(slug, key, lost) or "(nothing posted)"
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


def hold_meeting(
    steps: Sequence[Step],
    slug: str,
    key: str,
    hist: Sequence[Sequence[Any]],
    rounds: int = 0,
    lost: Sequence[Mapping[str, Any]] = (),
) -> None:
    """Once per run, when its agents are done. A meeting that breaks must not fail the run."""
    try:
        meeting(steps, slug, key, hist, rounds, lost)
    except Exception as e:
        print(f"(the team meeting stopped: {e})", flush=True)


MOVES_MAX = 10  # a ticket's moves in 24 hours: factories that keep handing it back to each other stop there
DECIDER = (
    "The {name} workflow has finished a task on {key}: its steps ran and its team met.\n"
    "What {name} does: {desc}\n\n"
    "The task's board, oldest first (each step's reply, what people posted, the team meeting's outcome):\n"
    "{board}\n\n"
    "The task can end here, or move with everything it posted to one of these workflows, which then runs it "
    "(id: name: what it does):\n{candidates}\n\n"
    'Answer "done" when nothing on the board calls for one of these workflows\' work, or the id of the one '
    "workflow the board shows the ticket needs next. Say why in one line."
)
Pick = Mapping[str, str]  # a factory a task may move to: id, slug, name, desc


def _seconds(at: Any) -> float | None:
    try:
        return datetime.datetime.fromisoformat(at).timestamp()
    except (TypeError, ValueError):
        return None


def _runs() -> list[dict[str, Any]]:
    """The lines of runs.jsonl that are JSON objects, oldest first."""
    try:
        lines = paths.runs_log().read_text(errors="replace").splitlines()
    except FileNotFoundError:
        return []
    rows: list[Any] = []
    for ln in lines:
        with contextlib.suppress(ValueError):
            rows.append(json.loads(ln))
    return [r for r in rows if isinstance(r, dict)]


def moves_today(key: str) -> int:
    """How often this ticket moved between factories in the 24 hours before now: its "moved" lines in runs.jsonl."""
    since = datetime.datetime.fromisoformat(now()).timestamp() - 86400
    rows = _runs()
    return sum(
        r.get("status") == "moved" and r.get("key") == key and (_seconds(r.get("at")) or 0) >= since for r in rows
    )


def capped(key: str) -> str | None:
    """The board's note when the ticket has moved as often as it may in 24 hours, else None."""
    if moves_today(key) < MOVES_MAX:
        return None
    return f"Done: {key or 'this task'} moved {MOVES_MAX} times in the last 24 hours, the most a ticket may."


def waiting(slug: str, key: str) -> bool:
    """Whether the ticket's task in slug waits for a person: its last run stopped at a person's step or a gate, or
    left a resume cursor (a run killed part way leaves one too). A run started there now would carry on from it."""
    if paths.run_state(slug, key).exists():
        return True
    last = [r for r in _runs() if r.get("slug") == slug and r.get("key") == key][-1:]
    return bool(last) and last[0].get("status") == "needs-you"


def installed(slug: str) -> Any:
    """The id of the workflow runs/<slug>.json was installed from: None for a playbook, or with no run-spec."""
    try:
        spec = json.loads(paths.run_spec(slug).read_text())
    except (OSError, ValueError):
        return None
    return spec.get("id") if isinstance(spec, dict) else None


def candidates(spec: Mapping[str, Any], slug: str) -> list[dict[str, str]]:
    """The factories in the plan's next a task here may move to: each one installed as itself, never this one.
    Another workflow or a playbook making the same slug holds its run-spec, and would run its own steps."""
    listed = spec.get("next")
    out: list[dict[str, str]] = []
    for c in listed if isinstance(listed, list) else []:
        if not (isinstance(c, dict) and isinstance(c.get("id"), str) and isinstance(c.get("slug"), str)):
            continue
        s = clean_slug(c["slug"])
        if s != clean_slug(slug) and installed(s) == c["id"]:
            out.append({"id": c["id"], "slug": s, "name": str(c.get("name") or s), "desc": str(c.get("desc") or "")})
    return out


def decision_prompt(spec: Mapping[str, Any], slug: str, key: str, board_text: str, cands: Sequence[Pick]) -> str:
    return DECIDER.format(
        name=str(spec.get("name") or slug),
        key=key or "(no ticket)",
        desc=str(spec.get("desc") or "(not described)"),
        board=board_text or "(nothing posted)",
        candidates="\n".join(f"- {c['id']}: {c['name']}: {c['desc'] or '(not described)'}" for c in cands),
    )


def decision_schema(cands: Sequence[Pick]) -> dict[str, Any]:
    """The decider's answer: "done" or one candidate's id, and why."""
    return {
        "type": "object",
        "required": ["decision", "why"],
        "properties": {
            "decision": {"type": "string", "enum": ["done", *(c["id"] for c in cands)]},
            "why": {"type": "string"},
        },
    }


def read_decision(res: Any, cands: Sequence[Pick]) -> tuple[Pick | None, str]:
    """The candidate an answer moves the task to (None: done here) and why. Anything but "done" or a listed id is
    done, and the why says what was wrong."""
    if not isinstance(res, dict) or not isinstance(res.get("decision"), str):
        return None, f"the decider gave no decision (it answered {json.dumps(res)[:200]})"
    why = " ".join(str(res.get("why") or "").split())[:500] or "(no reason given)"
    pick = res["decision"].strip()
    if pick == "done":
        return None, why
    for c in cands:
        if c["id"] == pick:
            return c, why
    return None, f"the decider answered {json.dumps(pick[:80])}, which is not a factory this task can move to"


def decide(
    spec: Mapping[str, Any], slug: str, key: str, board_text: str, cands: Sequence[Pick]
) -> tuple[Pick | None, str]:
    """One claude call with no tools, on the board as a step reads it: done here, or the candidate to move to,
    and why."""
    try:
        res = playbooks.claude(
            decision_prompt(spec, slug, key, board_text, cands),
            system=playbooks.ONLY_JSON,
            schema=decision_schema(cands),
            tag="decider",
        )
    except Exception as e:  # no claude, an error reply, or killed at the 15-minute cap
        return None, f"the decider failed: {e}"
    return read_decision(res, cands)


def blocked(pick: Pick, key: str) -> str | None:
    """Why the task cannot move to pick now, as its board says it, else None."""
    there, who = pick["name"], key or "the no-ticket task"
    if installed(pick["slug"]) != pick["id"]:
        return f"Done: {there} is not installed any more."
    if runner.latest_run(pick["slug"], key)[1]:
        return f"Done: {who} is already running in {there}."
    if waiting(pick["slug"], key):  # a person's step is never skipped: that task goes on when they continue it
        return f"Done: {who} is waiting for a person in {there}: continue it there first."
    return capped(key)  # again: another factory may have moved the ticket while this one decided


def move(pick: Pick, why: str, name: str, slug: str, key: str, note: Callable[[str], None]) -> dict[str, Any] | None:
    """The next factory's board gets a handoff post and a copy of every post of this task's, its run starts on the
    same ticket, and runs.jsonl says moved. None when it cannot: this board says why, and so does the next one if
    its run did not start."""
    nxt, there = pick["slug"], pick["name"]
    # checks to first log line as one start: a second move of the ticket into nxt at once finds this run going
    with runs.starting(), contextlib.ExitStack() as held:
        try:
            reason = blocked(pick, key)
            if reason:
                note(reason)
                return None
            # opened before the start: the 5-move cap counts this line, so a move it cannot record never starts
            record = held.enter_context(open(paths.runs_log(), "ab", buffering=0))
            posts = taskstats.posts(slug, key)
            board.post(
                nxt, key, name, f"Moved here from {name}: {why.rstrip('.')}. What it posted follows.", kind="handoff"
            )
            for p in posts:
                if p["text"].strip():  # a blank hand-edited line: nothing to move, and post() refuses it
                    # no step number: on the next board it would read as that factory's own step
                    who, kind, src = str(p.get("who") or "?"), str(p.get("kind") or "post"), str(p.get("from") or name)
                    board.post(nxt, key, who, p["text"], kind=kind, came_from=src)
        except Exception as e:
            note(f"Done: the move to {there} stopped ({e}).")
            return None
        at = now()  # taken before the start, so the next run's first log line is never older than the move
        try:
            started = runs.start_run(nxt, key)
        except Exception as e:
            started = {"ok": False, "error": str(e)}
        if started.get("ok"):
            line = {
                "slug": slug,
                "key": key,
                "status": "moved",
                "to": nxt,
                "toId": pick["id"],
                "why": why,
                "at": at,
                "kind": "workflow",
            }
            with keep_going("record the move"):  # the next run is going: the task moved, written down or not
                record.write((json.dumps(line) + "\n").encode())
            return {"id": pick["id"], "slug": nxt, "name": there, "why": why, "at": at}
    err = str(started.get("error") or "it did not start")  # its run did not start: nothing was recorded
    note(f"Done: {there} did not start: {err}")
    with keep_going("post to the board"):
        board.post(nxt, key, name, f"The move from {name} did not start here: {err}", kind="handoff")
    return None


def hand_on(
    spec: Mapping[str, Any], slug: str, key: str, lost: Sequence[Mapping[str, Any]] = ()
) -> dict[str, Any] | None:
    """A task's real end, after its meeting: None when it is done here, else where it moved ({id, slug, name, why,
    at}), with its runs.jsonl line written. A move that cannot happen leaves the task done, and its board says why.
    lost: the replies the board could not take, which the decider reads after it."""
    cands = candidates(spec, slug)
    if not cands:
        return None  # nowhere to move: done, and no decision to make

    def note(text: str) -> None:
        with keep_going("post to the board"):
            board.post(slug, key, "decision", text, kind="decision")

    cap = capped(key)
    if cap:  # no claude call at the cap
        note(cap)
        return None
    pick, why = decide(spec, slug, key, board.prompt_text(slug, key, lost), cands)
    if pick is None:
        note(f"Done: {why}")
        return None
    note(f"Move to {pick['name']}: {why}")
    return move(pick, why, str(spec.get("name") or slug), slug, key, note)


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

    # resume cursor: where the last run left off (past a person's step, at a gate's step, or after the last step it
    # finished). Resuming keeps it: the next save replaces it, so a run killed before then resumes here again
    state_file = paths.run_state(slug, key)
    i, rounds, status, met = 0, 0, "done", False
    outs: dict[int, tuple[Any, ...]] = {}
    hist: list[tuple[Any, ...]] = []
    lost: list[dict[str, Any]] = []  # step replies the board could not take: handed on from here instead
    if state_file.exists():
        try:
            st = json.loads(state_file.read_text())
            # another workflow making this slug was installed since the stop: its steps are not this task's. A cursor
            # or run-spec with no id (an older page sent none) cannot tell, so it resumes as before ids
            saved, now_id = st.get("id"), spec.get("id")
            if saved and now_id and saved != now_id:
                print(
                    f"NOT RESUMED: {slug} holds another workflow's steps now. Run {key or 'this task'} from the "
                    "page, which installs its own workflow again, to continue it."
                )
                sys.exit(1)
            i = st.get("i", 0)
            rounds = st.get("rounds", 0)
            # an agent step added since: meet again
            met = st.get("met", False) and all(s.get("who") == "human" for s in steps[i:])
            outs = {int(k): tuple(v) for k, v in (st.get("outs") or {}).items()}
            hist = [tuple(x) for x in st.get("hist") or []]
            print(f"(resuming {slug} {key} at step {i + 1})")
        except Exception:
            pass

    def save(at: int, met: bool) -> None:  # the cursor a re-run starts from
        tmp = state_file.with_name(f".{state_file.name}.{os.getpid()}.tmp")
        with contextlib.suppress(Exception):
            try:
                outs_json = {str(k): list(v) for k, v in outs.items()}
                cursor = {"i": at, "rounds": rounds, "met": met, "hist": hist, "outs": outs_json, "id": spec.get("id")}
                tmp.write_text(json.dumps(cursor))
                os.replace(tmp, state_file)  # whole or not at all: a run killed mid-write keeps the cursor before it
            finally:
                tmp.unlink(missing_ok=True)

    while i < len(steps):
        step = steps[i]
        n = i + 1
        who = step.get("name") or step.get("who")
        progress(slug, key, n, who, rounds=rounds)  # with the loop count so far, which the page's numbers read

        if step.get("who") == "human":
            status = "needs-you"
            if not met and all(s.get("who") == "human" for s in steps[i:]):  # only people's steps are left: meet now
                save(i, False)  # killed mid-meeting? the re-run meets again, then stops here
                hold_meeting(steps, slug, key, hist, rounds, lost)
                met = True
            save(i + 1, met)  # re-running continues AFTER you do the human step
            print(f"\nNEEDS YOU at step {n}: {step.get('do')}  (do it, then re-run: ai-fact run {slug} {key})")
            progress(slug, key, n, who, "needs-you", rounds=rounds)
            break

        remember(who, f"[{slug} {key}] step {n}: {step.get('do')}", "input", slug, key)
        looped = bool(lf and lt and lf <= n <= lt)
        with agent_free(step.get("name") or "agent", slug, key, n):  # same name run_step keys the session by
            # if the board cannot be read, the replies this run holds, as the board would show them
            context = board.render([board.entry(w, o, step=k, kind="step") for k, w, o in hist])
            with keep_going("read the board"):  # read once the agent is free: a person may have posted meanwhile
                context = board.prompt_text(slug, key, lost)
            post = board.post_command(slug, key, n)
            # cleaned once, here: the reply also reaches the agent's memory and the meeting's prompts
            read = playbooks.read_command(slug, key, n)
            out = board.clean(run_step(step, key, context, rules, post=post, slug=slug, looped=looped, read=read))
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
            save(i, met)  # Continue on the page does this step again, once the person has acted
            progress(slug, key, n, who, "needs-you", rounds=rounds)
            print(f"stopped: {who} raised a gate.")
            break

        nxt = i + 1
        if lf and lt and lf <= n <= lt and _looks_good(out):  # a clean reply ends the round: the rest is skipped
            rounds += 1
            nxt = lt
            print(f"(loop round {rounds}: clean at step {n}, on to step {lt + 1})")
        elif lf and lt and n == lt:
            rounds += 1
            if rounds < maxr:
                print(f"(loop round {rounds}: not clean yet, back to step {lf})")
                nxt = lf - 1
        save(nxt, met)  # killed in the next step? the re-run starts it again
        i = nxt

    if status == "done" and not met:
        save(len(steps), False)  # killed mid-meeting? the re-run holds only the meeting
        hold_meeting(steps, slug, key, hist, rounds, lost)
    moved = None
    if status == "done":  # its real end, after the meeting: done here, or on to the next factory
        state_file.unlink(missing_ok=True)
        try:
            moved = hand_on(spec, slug, key, lost)
        except Exception as e:  # a decision that breaks leaves the task done
            print(f"(the decision stopped: {e})", flush=True)
    final = "moved" if moved else status
    progress(slug, key, len(steps), "done", final, rounds=rounds)
    if status == "done":  # once per finished task: a stop at a person's step is not its end
        with keep_going("save this task's numbers"):
            taskstats.save(slug, key, taskstats.measure(slug, key, rounds), taskstats.life(slug, key)[0]["at"])
    if not moved:  # a move wrote its own line (where it went and why, which the page follows) as the run started
        with open(paths.runs_log(), "a") as f:
            f.write(json.dumps({"slug": slug, "key": key, "status": status, "at": now(), "kind": "workflow"}) + "\n")
    print(f"\nworkflow {slug} on {key or '(no ticket)'}: {final}" + (f" to {moved['slug']}" if moved else ""))
    sys.exit(0 if status == "done" else 1)
