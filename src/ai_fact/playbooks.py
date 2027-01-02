"""Playbook automation: start with zero playbooks and grow them from real work.

  ai-fact playbooks discover   new stuck moments from Claude Code session logs -> groups seen on 2 days ->
                                 a draft playbook (or glossary term, or one-line rule) per group -> tested -> patched once
  ai-fact playbooks prune      monthly: merge / delete / trim proposals for the playbooks it made
  ai-fact playbooks search <words...>  the 10 library playbooks that fit the words best, one line each
  ai-fact playbooks read <slug>  print a library playbook's SKILL.md
  ai-fact playbooks read <factory> <KEY or -> <step> <slug>  the same, as a workflow step's agent reads one: each
                                 read adds a line to logs/playbook-reads.jsonl

A person installs drafts and applies proposals and rules from the UI. State: ~/.ai-fact/playbooks/.
"""

import contextlib
import datetime
import difflib
import errno
import fcntl
import glob
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ai_fact import board, knowledge, memory, paths
from ai_fact import claude as claude_cmd

MARK = "<!-- made with ai-fact -->"
EVERY = "every task"  # where a rule goes when it can go wrong on any work: this app's block in ~/.claude/CLAUDE.md
START, END = "<!-- ai-fact lessons: start -->", "<!-- ai-fact lessons: end -->"  # that block's two marker lines
HEADING = "## Lessons from your sessions (ai-fact)"
MODEL = "opus"
MAX_DRAFTS = 3  # ponytail: caps a run's cost; groups over the cap are drafted next run
MAX_MOMENTS = 200  # newest open moments sent to grouping
COST = [0.0]

# A person pushing back on the agent. Broad on purpose: grouping drops the noise.
PUSHBACK = re.compile(
    r"^\s*(no|nope|nah|stop|wait|actually)\b"
    r"|\b(wrong|not what i|that'?s not|that is not|you (didn'?t|did not|forgot|missed|broke|ignored)"
    r"|i (told|said|asked) (you|u)|why (did|would|are|is) (you|u|it)|wtf|what the fuck|fuck|stupid"
    r"|revert|undo|(did|does)n'?t work|not working|still (broken|wrong|failing|not))\b|\?\?",
    re.I,
)
NOISE = (
    "<command-name>",
    "<command-message>",
    "<local-command-stdout>",
    "<local-command-caveat>",
    "[Request interrupted",
    "Caveat:",
    "<task-notification>",
    "Another Claude session sent a message",
    "<agent-message",
)  # older logs have no origin fields


def log(msg: str) -> None:
    say("", msg)


SAY = threading.Lock()


def say(tag: str, text: str) -> None:
    """Whole lines, one write each: four test plans stream at once and must not cut into each other."""
    with SAY:
        sys.stdout.write("".join(f"  [{tag}] {x}\n" if tag else f"{x}\n" for x in text.splitlines() if x.strip()))
        sys.stdout.flush()


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def local_day(at: str) -> str:
    """The date of a time in this machine's time zone, whatever UTC offset the time is written with."""
    return datetime.datetime.fromisoformat(at).astimezone().date().isoformat()


def later(at: str, than: str) -> bool:
    """Is at after than? Each may have its own UTC offset, so they are compared as times, not as text."""
    return datetime.datetime.fromisoformat(at).astimezone() > datetime.datetime.fromisoformat(than).astimezone()


def load(name: str, default: Any) -> Any:
    try:
        return json.loads((paths.playbooks_dir() / name).read_text())
    except Exception:
        return default


def dump(name: str, obj: Any) -> None:
    """Write whole-or-nothing, so the UI never reads half a file."""
    paths.playbooks_dir().mkdir(parents=True, exist_ok=True)
    tmp = paths.playbooks_dir() / f".{name}.tmp"
    tmp.write_text(json.dumps(obj, indent=1))
    os.replace(tmp, paths.playbooks_dir() / name)


@contextlib.contextmanager
def locked(name: str = "files", wait: bool = True) -> Iterator[None]:
    """files: a short lock around each read-change-write, shared with the UI's clicks.
    job: one discover or prune at a time (a click and the schedule can collide)."""
    paths.playbooks_dir().mkdir(parents=True, exist_ok=True)
    with open(paths.playbooks_dir() / f".{name}.lock", "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if not wait:
                raise SystemExit("discovery or pruning is already running: wait for it to finish") from None
            if name == "job":  # e.g. on the 1st, the daily discovery and the monthly pruning start together
                log("waiting for the other discovery or pruning run to finish")
            fcntl.flock(fh, fcntl.LOCK_EX)
        yield


def change(name: str, default: Any, fn: Callable[..., Any]) -> Any:
    """Re-read the file, apply fn, write it back, under the files lock."""
    with locked():
        obj = load(name, default)
        out = fn(obj)
        dump(name, obj)
        return out


def slugify(s: str | None, empty: str = "playbook") -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:60] or empty


# ---------- installed skills ----------


def skill_meta(text: str, fallback: str) -> tuple[str, str]:
    """name + description the way Claude Code reads a SKILL.md: frontmatter, else its first line."""
    text = text.lstrip("﻿")
    vals: dict[str, str] = {}
    m = re.match(r"---[ \t]*\n(.*?)\n---", text, re.S)
    if m:
        lines = m.group(1).splitlines()
        for i, ln in enumerate(lines):
            k, sep, v = ln.partition(":")
            if sep and k in ("name", "description"):
                v = v.strip()
                if v in ("", "|", "|-", ">", ">-"):  # block scalar: the indented lines under it
                    block: list[str] = []
                    for x in lines[i + 1 :]:
                        if x.strip() and x[:1] not in " \t":
                            break
                        block.append(x.strip())
                    v = " ".join(block)
                vals[k] = v.strip().strip("'\"")
    if not vals.get("description"):
        body = text[m.end() :] if m else text
        vals["description"] = next(
            (ln.strip().lstrip("#").strip() for ln in body.splitlines() if ln.strip() and ln.strip() != "---"), ""
        )
    return vals.get("name") or fallback, vals["description"]


def list_skills() -> list[dict[str, str]]:
    """Every skill Claude Code loads from ~/.claude/skills: slug, name, description."""
    out: list[dict[str, str]] = []
    for f in sorted(paths.skills_dir().glob("*/SKILL.md")):
        try:
            text = f.read_text(errors="replace")[:8000]
        except OSError:  # no permission, a link loop or a dangling link: not a skill to list
            continue
        name, desc = skill_meta(text, f.parent.name)
        out.append({"slug": f.parent.name, "name": name, "description": desc})
    return out


def skill_owned(slug: str) -> bool:
    """May this app write ~/.claude/skills/<slug>/? Only if it's empty or this app made it
    (its marker, or a run-spec it wrote). Never over a skill someone wrote by hand."""
    d = paths.skills_dir() / slug
    if not d.exists():
        return True
    f = d / "SKILL.md"
    if f.exists() and MARK in f.read_text(errors="replace"):
        return True
    try:
        return not json.loads(paths.run_spec(slug).read_text()).get("external")
    except Exception:
        return False


def made_here(slug: str) -> bool:
    """Is ~/.claude/skills/<slug>/SKILL.md a playbook this app made: there, and holding this app's marker?"""
    f = paths.skills_dir() / slug / "SKILL.md"
    return bool(slug) and f.is_file() and MARK in f.read_text(errors="replace")


# ---------- reading session logs ----------


def flat(t: str) -> str:
    t = re.sub(r"<system-reminder>.*?</system-reminder>", " ", t, flags=re.S)
    t = re.sub(r"<pasted_content[^>]*>.*?</pasted_content[^>]*>", " [pasted text] ", t, flags=re.S)
    return re.sub(r"\s+", " ", t).strip()


def typed(content: Any) -> str:
    """What a person typed: plain text only, not tool results or injected notes."""
    if isinstance(content, str):
        return flat(content)
    if isinstance(content, list) and content and all(isinstance(c, dict) and c.get("type") == "text" for c in content):
        return flat(" ".join(c.get("text", "") for c in content))
    return ""


def by_person(e: dict[str, Any]) -> bool:
    """Did a person start this turn? Claude Code marks the others: a background task finishing
    (task-notification), a schedule firing (scheduled), another Claude session (peer)."""
    return (e.get("origin") or {}).get("kind") in (None, "human") and e.get("turnOrigin") in (None, "human")


def moment(e: dict[str, Any], c: dict[str, Any], kind: str, agent: str, person: str) -> dict[str, Any]:
    return {
        "id": (e.get("uuid") or "")[:12],
        "at": e.get("timestamp", ""),
        "session": (e.get("sessionId") or "")[:8],
        "kind": kind,
        "task": c.get("task", ""),
        "agent": agent[-500:],
        "person": person[:500],
        "after": "",
        "status": "open",
    }


def scan(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Stuck moments in session logs written since the last scan (first scan: last 30 days).
    Also counts Skill uses, for pruning. Reads only what people typed and what the agent said."""
    files, usage = state.setdefault("files", {}), state.setdefault("usage", {})
    found: list[dict[str, Any]] = []
    cutoff = time.time() - 30 * 86400
    for f in glob.glob(str(paths.projects_dir() / "*" / "*.jsonl")):
        size = os.path.getsize(f)
        c = files.get(f) or {"off": 0}
        if size < c["off"]:
            c = {"off": 0}  # file was replaced: read it again
        if size == c["off"] or (not c["off"] and os.path.getmtime(f) < cutoff):
            continue
        files[f] = c
        pending: dict[str, Any] | None = None
        with open(f, "rb") as fh:
            fh.seek(c["off"])
            for raw in iter(fh.readline, b""):
                if not raw.endswith(b"\n"):
                    break  # half-written line: read it next time
                c["off"] += len(raw)
                if c.get("headless") or (b'"type":"user"' not in raw and b'"type":"assistant"' not in raw):
                    continue
                try:
                    e = json.loads(raw)
                except ValueError:
                    continue
                if str(e.get("entrypoint", "")).startswith("sdk"):
                    c["headless"] = True  # a claude -p run: no person in the loop
                    continue
                if e.get("isSidechain"):
                    continue
                parts = (e.get("message") or {}).get("content")
                if e.get("type") == "assistant":
                    for p in parts if isinstance(parts, list) else []:
                        if p.get("type") == "text" and p.get("text", "").strip():
                            c["last"] = flat(p["text"])[-600:]
                            if pending is not None:
                                pending["after"], pending = c["last"], None
                        elif p.get("type") == "tool_use" and p.get("name") == "AskUserQuestion":
                            qs = (p.get("input") or {}).get("questions") or []
                            c["ask"] = [p.get("id"), " / ".join(q.get("question", "") for q in qs)[:500]]
                        elif p.get("type") == "tool_use" and p.get("name") == "Skill":
                            usage.setdefault(str((p.get("input") or {}).get("skill", "")), []).append(
                                e.get("timestamp", "")[:10]
                            )
                    continue
                if e.get("isMeta") or e.get("isCompactSummary") or e.get("isVisibleInTranscriptOnly"):
                    continue
                if isinstance(parts, list) and c.get("ask"):
                    for p in parts:
                        if (
                            isinstance(p, dict)
                            and p.get("type") == "tool_result"
                            and p.get("tool_use_id") == c["ask"][0]
                        ):
                            body = p.get("content")
                            body = (
                                body
                                if isinstance(body, str)
                                else " ".join(x.get("text", "") for x in body or [] if isinstance(x, dict))
                            )
                            pending = moment(e, c, "asked", c["ask"][1], flat(body))
                            found.append(pending)
                            c["ask"] = None
                t = typed(parts)
                if not t or t.startswith(NOISE) or not by_person(e):
                    continue
                if not c.get("task"):
                    c["task"] = t[:300]  # the session's first ask: what the work was
                elif c.get("last") and PUSHBACK.search(t):
                    pending = moment(e, c, "corrected", c["last"], t)
                    found.append(pending)
    return found


# ---------- asking Claude ----------

FIELD = re.compile(r'"(\w+)":\s*("(?:[^"\\]|\\.)*"|true|false)')  # a finished "key": "value" in a JSON answer


def read_stream(lines: Iterable[str], tag: str) -> tuple[dict[str, Any] | None, list[str]]:
    """Print a claude -p stream-json run as it happens: its text line by line, and each field of a
    JSON answer once that field is complete. The CLI hides thinking; only its size shows.
    Returns the final result event (None if there was none) and the lines that weren't JSON."""
    res: dict[str, Any] | None = None
    raw: list[str] = []
    text, js, shown, think, t0 = "", "", 0, 0, time.time()
    for ln in lines:
        try:
            e = json.loads(ln)
        except ValueError:
            raw.append(ln)
            say(tag, ln)
            continue
        if e.get("type") == "result":
            res = e
        elif e.get("subtype") == "thinking_tokens" and (e.get("estimated_tokens") or 0) >= think + 1000:
            think = e["estimated_tokens"]
            say(tag, f"thinking (about {think:,} tokens so far)")
        elif e.get("type") == "stream_event":
            d = (e.get("event") or {}).get("delta") or {}
            if d.get("type") == "text_delta":
                *done, text = (text + d.get("text", "")).split("\n")
                for x in done:
                    say(tag, x)
            elif d.get("type") == "input_json_delta":
                js += d.get("partial_json", "")
                found = FIELD.findall(js)  # ponytail: rescans the answer each delta; fine below ~100 KB
                for k, v in found[shown:]:
                    if v != '""':  # an empty field is noise in the log
                        say(tag, f"{k}: {json.loads(v)[:240] if v.startswith(chr(34)) else v}")
                shown = len(found)
    say(tag, text)
    if res:
        say(tag, f"finished in {time.time() - t0:.0f}s, ${res.get('total_cost_usd') or 0:.2f}")
    return res, raw


def feed(p: subprocess.Popen[str], prompt: str) -> None:
    try:
        assert p.stdin is not None  # stdin=PIPE
        p.stdin.write(prompt)
        p.stdin.close()
    except OSError:
        pass  # claude quit before reading it: its own error shows in the stream


def claude(
    prompt: str,
    system: str | None = None,
    schema: dict[str, Any] | None = None,
    playbook: str | None = None,
    tag: str = "claude",
) -> Any:
    """One claude -p call: no tools, no MCP, no saved session (so the miner never mines itself).
    system replaces the system prompt; playbook makes it a plain worker that has only that playbook.
    Streams, so the run log shows what Claude is writing while it writes it."""
    say(tag, f"asking Claude ({MODEL})")
    p = claude_cmd.start_job(model=MODEL, system=system, schema=schema, playbook=playbook)
    threading.Thread(target=feed, args=(p, prompt), daemon=True).start()  # the prompt goes on stdin
    timer = threading.Timer(900, p.kill)  # 15 minutes, same cap as before
    timer.start()
    try:
        assert p.stdout is not None  # stdout=PIPE
        out, raw = read_stream(p.stdout, tag)
    finally:
        timer.cancel()
        p.wait()
    if out is None:
        raise RuntimeError(("".join(raw) or f"claude exited with code {p.returncode} and no answer").strip()[-300:])
    COST[0] += out.get("total_cost_usd") or 0
    if out.get("is_error"):
        raise RuntimeError(str(out.get("result"))[:300])
    return out.get("structured_output") if schema else (out.get("result") or "").strip()


ONLY_JSON = "You review logs of AI agents doing real work. Reply only with the JSON the schema asks for."
ONLY_SKILL = "You write Anthropic Agent Skills (SKILL.md files). Reply with the file only, no code fences."

GROUPS: dict[str, Any] = {
    "type": "object",
    "required": ["groups"],
    "properties": {
        "groups": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["name", "kind", "stuck", "ids"],
                "properties": {
                    "name": {"type": "string"},
                    "kind": {"type": "string", "enum": ["playbook", "term", "rule"]},
                    "stuck": {"type": "string"},
                    "ids": {"type": "array", "items": {"type": "string"}},
                    "covered_by": {"type": "string"},
                    "term": {"type": "string"},
                    "means": {"type": "string"},
                    "rule": {"type": "string"},
                    "example": {"type": "string"},
                    "where": {"type": "string"},
                    "repeat_of": {"type": "string"},
                },
            },
        }
    },
}
CASES: dict[str, Any] = {
    "type": "object",
    "required": ["cases"],
    "properties": {
        "cases": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["request", "must"],
                "properties": {"request": {"type": "string"}, "must": {"type": "string"}},
            },
        }
    },
}
VERDICTS: dict[str, Any] = {
    "type": "object",
    "required": ["results"],
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["pass", "why"],
                "properties": {"pass": {"type": "boolean"}, "why": {"type": "string"}},
            },
        }
    },
}
PROPOSALS: dict[str, Any] = {
    "type": "object",
    "required": ["proposals"],
    "properties": {
        "proposals": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["action", "targets", "reason"],
                "properties": {
                    "action": {"type": "string", "enum": ["merge", "delete", "trim"]},
                    "targets": {"type": "array", "items": {"type": "string"}},
                    "reason": {"type": "string"},
                    "text": {"type": "string"},
                },
            },
        }
    },
}


def line(m: dict[str, Any]) -> str:
    return (
        f"[{m['id']}] {m['at'][:10]} session {m['session']} ({m['kind']}) | task: {m['task'][:140]} "
        f"| agent: {m['agent'][-220:]} | person: {m['person'][:220]}"
    )


def block(m: dict[str, Any]) -> str:
    return (
        f"- task: {m['task']}\n  agent did: {m['agent']}\n  person said: {m['person']}\n"
        f"  what fixed it: {m['after'] or '(not recorded)'}"
    )


def skill_text(raw: str, slug: str) -> str:
    """Clean a drafted SKILL.md: no fences, our name, our marker."""
    t = re.sub(r"^```[a-z]*\n|\n```\s*$", "", raw.strip())
    t = re.sub(r"(?m)^name:.*$", f"name: {slug}", t, count=1)
    return t.replace(MARK, "").rstrip() + f"\n\n{MARK}\n"


def run_cases(text: str, cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The agent with the playbook loaded plans each request; an independent judge grades the plans."""
    ask = (
        'A teammate asks: "{}"\n\nDon\'t do the work. Reply with the plan you would follow: '
        "numbered steps, naming the exact tool, command or system at each step."
    )
    with ThreadPoolExecutor(4) as ex:
        plans = list(
            ex.map(
                lambda ic: claude(ask.format(ic[1]["request"]), playbook=text, tag=f"plan {ic[0] + 1}"),
                enumerate(cases),
            )
        )
    graded = "\n\n".join(
        f"Case {i + 1}\nrequest: {c['request']}\nmust: {c['must']}\nplan:\n{p[:2500]}"
        for i, (c, p) in enumerate(zip(cases, plans, strict=False))
    )
    res = claude(
        f'Playbook:\n{text}\n\nFor each case: does the plan do everything in "must" and avoid the '
        f"mistake the playbook exists to prevent? Be strict. One result per case, same order.\n\n{graded}",
        system=ONLY_JSON,
        schema=VERDICTS,
        tag="judge",
    )["results"]
    res += [{"pass": False, "why": "the judge gave no verdict"}] * (len(cases) - len(res))
    return [
        {"request": c["request"], "must": c["must"], "plan": p[:1500], "pass": bool(v["pass"]), "why": v["why"]}
        for c, p, v in zip(cases, plans, res, strict=False)
    ]


def draft(g: dict[str, Any], ms: list[dict[str, Any]], slug: str) -> tuple[str, list[dict[str, Any]], bool]:
    """Golden run -> short SKILL.md -> 4 messy test requests -> patch what failed, once."""
    log("  writing it from the moments that fixed it")
    text = skill_text(
        claude(
            f"An AI agent kept getting stuck on this: {g['stuck']}\n\nThe real moments (the fix is the golden run):\n"
            + "\n".join(block(m) for m in ms)
            + f"\n\nWrite a SKILL.md playbook so the agent gets it right the first time. Format:\n---\nname: {slug}\n"
            "description: <one line: when to use it, in the words people used>\n---\n## When to use\n"
            "## Terms (team words -> the real system names; leave out if none)\n## Steps (which tool or system, in order)\n"
            "## Done when (how to check the result is right)\n\nUnder 15 lines below the frontmatter. "
            "Only rules these moments back up. No hypothetical rules.",
            system=ONLY_SKILL,
            tag="write",
        ),
        slug,
    )
    cases = claude(
        f"Playbook:\n{text}\n\nIt came from these moments:\n"
        + "\n".join(line(m) for m in ms)
        + "\n\nWrite 4 short requests a teammate would really send where this playbook should apply. "
        'Make them slightly messy: other wording, team jargon, a missing detail. For each, "must": '
        "what a correct run has to do, from Done when and the original mistake.",
        system=ONLY_JSON,
        schema=CASES,
        tag="cases",
    )["cases"][:5]
    log(f"  testing it on {len(cases)} made-up requests")
    tests = run_cases(text, cases)
    failed = [t for t in tests if not t["pass"]]
    if failed:  # patch only what broke, then re-run every case: a patch can break one that passed
        log(f"  tests {len(tests) - len(failed)}/{len(tests)} pass, patching")
        text = skill_text(
            claude(
                "This playbook failed these tests:\n\n"
                + "\n\n".join(f"request: {t['request']}\nmust: {t['must']}\nwhy it failed: {t['why']}" for t in failed)
                + f"\n\nPatch it with the smallest change: one rule or example per failure, nothing else. "
                f"Reply with the whole SKILL.md.\n\n{text}",
                system=ONLY_SKILL,
                tag="patch",
            ),
            slug,
        )
        tests = run_cases(text, cases)
    return text, tests, bool(failed)


def seen_again(rec: dict[str, Any], ms: list[dict[str, Any]], since: str) -> int:
    """Add to rec's again the local day of each moment after rec[since], when its rule was applied or its playbook
    installed, once per moment: rec keeps the ids it counted (again_ids), as a run stopped before it saved its
    moments' statuses leaves them open for the next run to count. Returns how many it added."""
    counted = rec.get("again_ids") or []
    new = [m for m in ms if later(m["at"], rec[since]) and m["id"] not in counted]
    rec["again"] = sorted([*(rec.get("again") or []), *(local_day(m["at"]) for m in new)])
    rec["again_ids"] = [*counted, *(m["id"] for m in new)]
    return len(new)


def one_line(s: Any) -> str:
    """s on one line with no invisible character (zero-width, direction mark, tag): what a person approves is what
    is written."""
    return " ".join("".join(ch for ch in str(s or "") if ch.isprintable() or ch.isspace()).split())


def offer(g: dict[str, Any], ms: list[dict[str, Any]], where: str, days: int, ours: Mapping[str, str]) -> bool:
    """Offer a group's one-line rule for every task, or for one playbook this app made (ours). False when it is not
    offered: the log says why, and the moments are left as they are (a rule group's stay open; discover then marks a
    covered group's covered, as with no rule)."""
    text = one_line(g.get("rule"))
    slug = EVERY if where.strip().lower() == EVERY else slugify(where, "")
    f = paths.skills_dir() / slug / "SKILL.md"
    why = ""
    if not text:
        why = "it has no rule"
    elif not slug:
        why = "it names no playbook"
    elif slug != EVERY and slug not in ours and not f.exists():
        why = f"{slug} is not installed"
    elif slug != EVERY and slug not in ours:
        why = (
            f"this app writes {slug} from a workflow or watcher"
            if generated(slug)
            else f"{slug} is not a playbook this app made"
        )
    old = f.read_text(errors="replace") if slug in ours else ""
    r: dict[str, Any] = {
        "id": uuid.uuid4().hex[:10],
        "rule": text,
        "example": one_line(g.get("example")),
        "where": slug,
        "ids": [m["id"] for m in ms],
        "days": days,
        "status": "proposed",
        "at": now(),
        "applied_at": None,
        "again": [],
    } | ({"base": hashlib.sha256(old.encode()).hexdigest()} if slug in ours else {})

    def add(rs: list[dict[str, Any]]) -> str:
        if any(x["rule"].casefold() == text.casefold() and x["status"] in ("proposed", "applied") for x in rs):
            return "it is waiting or in use already"
        if slug in ours and with_rules(old, f"- {text}") == old:
            return f"{slug} has it already"
        rs.append(r)
        return ""

    why = why or change("rules.json", [], add)
    if why:
        log(f"not offered, {why}: {text or g['name']}")
        return False
    for m in ms:
        m["status"] = "rule:" + r["id"]
    log(f"rule for {slug} ({len(ms)}x on {days} days): {text}")
    return True


# ---------- the two jobs ----------


def discover() -> None:
    state, moments = load("state.json", {}), load("moments.json", [])
    t0 = time.time()
    new = scan(state)
    seen = {m["id"] for m in moments}
    moments += [m for m in new if m["id"] not in seen]
    moments.sort(key=lambda m: m["at"])
    # messages sent in a row to the same agent reply are one moment: keep every word of them
    one: dict[Any, dict[str, Any]] = {}
    for m in moments:
        k = (m["session"], m["agent"]) if m["status"] == "open" else m["id"]
        if m["status"] == "open" and k in one:
            m["person"] = (one.pop(k)["person"] + " / " + m["person"])[:500]
        one[k] = m
    moments = list(one.values())
    new = [m for m in moments if m["id"] not in seen]
    month_ago = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=30)).isoformat()
    for m in moments:
        if m["status"] == "open" and m["at"] < month_ago:
            m["status"] = "expired"
    dump("state.json", state)
    dump("moments.json", moments)
    log(
        f"scan: {len(state['files'])} session logs, {len(new)} new stuck moments "
        f"({sum(m['kind'] == 'corrected' for m in new)} pushback, {sum(m['kind'] == 'asked' for m in new)} "
        f"questions) in {time.time() - t0:.0f}s"
    )
    pool = [m for m in moments if m["status"] == "open"][-MAX_MOMENTS:]
    drafts = load("drafts.json", {})
    made = 0
    if len(pool) >= 2:
        log(f"grouping the {len(pool)} newest open moments by cause (a minute or two)")
        found = list_skills()
        skills = "\n".join(f"- {s['name']}: {s['description'][:150]}" for s in found)
        ours = {s["slug"]: s["description"] for s in found if made_here(s["slug"]) and not generated(s["slug"])}
        applied = {r["id"]: r for r in load("rules.json", []) if r.get("status") == "applied"}
        groups = claude(
            "Moments where an AI agent doing real work got stuck: a person pushed back on it (corrected), or it "
            "had to ask (asked). Each line: [id] date session (kind) | task | agent said | person said.\n\n"
            "Group the moments that share ONE cause: the same missing knowledge or the same wrong habit, even if "
            "worded differently. Leave out one-offs and plain frustration with no lesson in it.\n"
            "- kind playbook: written steps or checks would have prevented it.\n"
            "- kind term: a vocabulary mix-up (a team's word means one specific thing in the system); set term "
            "(the word people used) and means (what it really maps to).\n"
            "- kind rule: one short line would have prevented it. Set rule (one line, in plain words: what to do "
            "instead), example (one sentence: the moment it came from and what the person said) and where: "
            '"every task", or the slug of ONE installed playbook this app made (listed below). "every task" is only '
            "for a lesson that can go wrong on any kind of work; a lesson for one kind of job goes to that job's "
            "playbook; if no installed playbook this app made fits a one-job lesson, use kind playbook.\n"
            "- covered_by: an installed skill below that already covers it, else empty. When that is a playbook "
            "this app made, you may also set rule and example: a line to add to it.\n"
            "- repeat_of: when these moments are the mistake an applied rule below was for, happening again, that "
            "rule's id, else empty.\n"
            "- name: short kebab-case job name. stuck: one plain sentence on what keeps going wrong.\n\n"
            f"Installed skills:\n{skills}\n\n"
            "Playbooks this app made (slug: when to use it):\n"
            + ("\n".join(f"- {s}: {d[:150]}" for s, d in ours.items()) or "(none)")
            + "\n\nApplied rules (id: rule):\n"
            + ("\n".join(f"- {i}: {r['rule']}" for i, r in applied.items()) or "(none)")
            + "\n\nMoments:\n"
            + "\n".join(line(m) for m in pool),
            system=ONLY_JSON,
            schema=GROUPS,
            tag="group",
        )["groups"]
        byid = {m["id"]: m for m in pool}
        for g in sorted(groups, key=lambda g: -len(g["ids"])):
            ms = [byid[i] for i in dict.fromkeys(g["ids"]) if i in byid]
            # an applied rule's line written again names that rule, as repeat_of does
            said = one_line(g.get("rule")).casefold()
            same = [x for x in applied.values() if said and x["rule"].casefold() == said]
            r = applied.get(g.get("repeat_of") or "") or (same[0] if same else None)
            if r:  # the mistake an applied rule was for, again: it counts for that rule and forms no group
                n = change(
                    "rules.json",
                    [],
                    lambda rs, i=r["id"], ms=ms: sum(seen_again(x, ms, "applied_at") for x in rs if x["id"] == i),
                )
                for m in ms:
                    m["status"] = "again:" + r["id"]
                log(f"seen again {n}x since it was applied: {r['rule']}")
                continue
            sessions = len({m["session"] for m in ms})
            days = len({local_day(m["at"]) for m in ms})
            if days < 2:
                continue  # seen on one day so far: stays open for later runs
            if g.get("covered_by"):
                c = g["covered_by"]
                # a playbook installed from discovery, with a count: its mistake came back
                if "again" in drafts.get(c, {}) and drafts[c]["status"] == "installed":
                    n = change("drafts.json", {}, lambda d, c=c, ms=ms: seen_again(d[c], ms, "installed_at"))
                    log(f"  seen again {n}x since {c} was installed")
                if g.get("rule") and slugify(c, "") in ours and offer(g, ms, c, days, ours):
                    continue
                log(f"covered: {g['name']} -> already in {c} ({len(ms)}x)")
                for m in ms:
                    m["status"] = "covered:" + c
                continue
            if g["kind"] == "term":
                term = {
                    "id": ms[0]["id"],
                    "term": g.get("term") or g["name"],
                    "means": g.get("means", ""),
                    "stuck": g["stuck"],
                    "ids": [m["id"] for m in ms],
                    "status": "proposed",
                    "at": now(),
                }
                change("terms.json", [], lambda t, x=term: t.append(x))
                for m in ms:
                    m["status"] = "term"
                log(f"term: {g.get('term') or g['name']} -> {g.get('means', '')} ({len(ms)}x)")
                continue
            if g["kind"] == "rule":
                offer(g, ms, g.get("where") or "", days, ours)
                continue
            if made >= MAX_DRAFTS:
                log(f"later: {g['name']} ({len(ms)}x) waits for the next run (cap {MAX_DRAFTS} drafts a run)")
                continue
            slug = slugify(g["name"])
            while slug in drafts or (paths.skills_dir() / slug).exists():
                slug += "-2"
            log(f"draft: {slug} ({len(ms)}x on {days} days): {g['stuck']}")
            try:
                text, tests, patched = draft(g, ms, slug)
            except Exception as e:  # one bad draft shouldn't stop the rest
                log(f"  failed: {e}")
                continue
            (paths.playbooks_dir() / "drafts" / slug).mkdir(parents=True, exist_ok=True)
            (paths.playbooks_dir() / "drafts" / slug / "SKILL.md").write_text(text)
            ok = sum(t["pass"] for t in tests)
            drafts[slug] = {
                "name": slug,
                "stuck": g["stuck"],
                "ids": [m["id"] for m in ms],
                "sessions": sessions,
                "days": days,
                "tests": tests,
                "patched": patched,
                "created": now(),
                "status": "ready" if tests and ok == len(tests) else "needs review",
            }
            change("drafts.json", {}, lambda d, k=slug: d.__setitem__(k, drafts[k]))
            for m in ms:
                m["status"] = "draft:" + slug
            made += 1
            log(f"  tests {ok}/{len(tests)} pass{' after one patch' if patched else ''}")
            dump("moments.json", moments)
    dump("moments.json", moments)
    state["last_discover"] = {
        "at": now(),
        "moments": len(new),
        "open": sum(m["status"] == "open" for m in moments),
        "drafts": made,
        "cost": round(COST[0], 2),
    }
    dump("state.json", state)
    log(
        f"done: {made} new drafts, {state['last_discover']['open']} moments still waiting to recur, cost ${COST[0]:.2f}"
    )


def prune() -> None:
    state = load("state.json", {})
    scan(state)  # catch up on usage first
    ninety = (datetime.date.today() - datetime.timedelta(days=90)).isoformat()
    state["usage"] = {k: [d for d in v if d >= ninety] for k, v in state.get("usage", {}).items()}
    dump("state.json", state)
    drafts = load("drafts.json", {})
    ours = {
        s: d
        for s, d in drafts.items()
        if d.get("status") == "installed" and (paths.skills_dir() / s / "SKILL.md").exists()
    }
    if not ours:
        log("nothing installed by discovery yet: nothing to prune")
        return
    month = (datetime.date.today() - datetime.timedelta(days=30)).isoformat()
    uses = {s: sum(d >= month for d in state["usage"].get(s, [])) for s in ours}
    mine = "\n\n".join(
        f"### {s} (used {uses[s]}x in 30 days, installed {d.get('installed_at', '')[:10]})\n"
        f"{(paths.skills_dir() / s / 'SKILL.md').read_text()}"
        for s, d in ours.items()
    )
    others = "\n".join(f"- {x['name']}: {x['description'][:150]}" for x in list_skills() if x["slug"] not in ours)
    props = claude(
        f"Playbooks this system made and installed:\n\n{mine}\n\nOther installed skills:\n{others}\n\n"
        "Propose pruning, each with a concrete reason:\n- merge: two of OUR playbooks do the same job. "
        "targets = [keep, drop]; text = the merged SKILL.md.\n- delete: one of OUR playbooks is unused 30+ days "
        "and installed 30+ days ago, or duplicates another skill. targets = [it].\n- trim: a rule in one of OUR "
        "playbooks is stale. targets = [it]; text = the SKILL.md without it.\nOnly our playbooks can be targets. "
        "No proposal without a reason.",
        system=ONLY_JSON,
        schema=PROPOSALS,
        tag="prune",
    )["proposals"]
    keep = [
        p
        for p in props
        if p["targets"] and all(t in ours for t in p["targets"]) and (p["action"] == "delete" or p.get("text"))
    ]
    rows = [{**p, "id": f"{int(time.time())}-{i}", "status": "open", "at": now()} for i, p in enumerate(keep)]
    change("proposals.json", [], lambda ps: ps.extend(rows))
    for p in rows:
        log(f"{p['action']}: {', '.join(p['targets'])} ({p['reason']})")
    state["last_prune"] = {"at": now(), "proposals": len(keep), "cost": round(COST[0], 2)}
    dump("state.json", state)
    log(f"done: {len(keep)} proposals for you to apply or dismiss, cost ${COST[0]:.2f}")


# ---------- what the UI reads and does ----------


def summary() -> dict[str, Any]:
    st, drafts, terms = load("state.json", {}), load("drafts.json", {}), load("terms.json", [])
    rules = load("rules.json", [])
    month = (datetime.date.today() - datetime.timedelta(days=30)).isoformat()

    def row(s: str, d: dict[str, Any]) -> dict[str, Any]:
        return {
            "slug": s,
            "stuck": d["stuck"],
            "seen": len(d["ids"]),
            "sessions": d["sessions"],
            "status": d["status"],
            "pass": sum(t["pass"] for t in d["tests"]),
            "total": len(d["tests"]),
            "patched": d.get("patched"),
            "created": d["created"],
            "uses": sum(x >= month for x in st.get("usage", {}).get(s, [])),
            **({"days": d["days"]} if "days" in d else {}),  # a draft from before the 2-day rule has none
        }

    return {
        "drafts": [row(s, d) for s, d in drafts.items() if d["status"] in ("ready", "needs review")],
        "installed": [
            row(s, d) | ({"again": len(d["again"])} if "again" in d else {})  # none: installed before it was counted
            for s, d in drafts.items()
            if d["status"] == "installed"
        ],
        "terms": [t for t in terms if t["status"] == "proposed"],
        "glossary": [t for t in terms if t["status"] == "added"],
        "rules": [r for r in rules if r["status"] == "proposed"],
        "rules_in_use": [r for r in rules if r["status"] == "applied"],
        "proposals": [p for p in load("proposals.json", []) if p["status"] == "open"],
        "last": {"discover": st.get("last_discover"), "prune": st.get("last_prune")},
    }


def view(slug: str) -> dict[str, Any]:
    d = load("drafts.json", {}).get(slug)
    if not d:
        return {"error": "no such playbook"}
    f = (
        paths.skills_dir() / slug / "SKILL.md"
        if d["status"] == "installed"
        else paths.playbooks_dir() / "drafts" / slug / "SKILL.md"
    )
    ms = {m["id"]: m for m in load("moments.json", [])}
    return {
        "slug": slug,
        "skill": f.read_text() if f.exists() else "",
        "meta": d,
        "moments": [ms[i] for i in d["ids"] if i in ms],
    }


def write_glossary(terms: list[dict[str, Any]]) -> None:
    added = [t for t in terms if t["status"] == "added"]
    if not skill_owned("team-terms"):
        raise ValueError("~/.claude/skills/team-terms/ is a skill made outside this app")
    (paths.skills_dir() / "team-terms").mkdir(parents=True, exist_ok=True)
    (paths.skills_dir() / "team-terms" / "SKILL.md").write_text(
        "---\nname: team-terms\ndescription: What our teams' words mean in our systems. Use when a request uses "
        "team jargon or a word could mean two things.\n---\n\n# Team terms\n\n"
        + "\n".join(f"- **{t['term']}** means {t['means']}" for t in added)
        + f"\n\n{MARK}\n"
    )


BROKEN = (
    "~/.claude/CLAUDE.md has a broken ai-fact lessons block (a marker is missing, doubled or out of order), so nothing "
    "was changed: fix its markers by hand"
)
READ_ONLY = "~/.claude/CLAUDE.md is read-only, so nothing was changed: make it writable, then try again"
LOOP = "~/.claude/CLAUDE.md is a link that loops back to itself, so nothing was changed: point it at a file"
MARKERS = re.compile(rb"^(" + re.escape(START.encode()) + rb"|" + re.escape(END.encode()) + rb")\r?$", re.M)


def unchanged(could_not: str, e: OSError) -> str:
    """The sentence for a read or write of CLAUDE.md that failed: its reason, with no errno or temp file's path."""
    why = (e.strerror or "unknown error").lower()
    return f"~/.claude/CLAUDE.md could not be {could_not} ({why}), so nothing was changed"


def write_lessons(rules: list[dict[str, Any]]) -> str | None:
    """Rebuild this app's block in ~/.claude/CLAUDE.md from the rules in use for every task. With none, its lines go,
    and the blank line added before it too while every byte above the block is as this app left it: a moved block
    or an edit above it keeps each byte outside the markers. Returns an error, or None."""
    f = Path(os.path.realpath(paths.claude_md()))  # a symlink's target is written, and the link stays
    try:
        old: bytes | None = f.read_bytes()
    except FileNotFoundError:
        old = None
    except OSError as e:  # in a link loop realpath stops at a link, and reading it fails with ELOOP
        return LOOP if e.errno == errno.ELOOP else unchanged("read", e)
    text, st = old or b"", load("claude-md.json", {})
    marks = list(MARKERS.finditer(text))
    if [m.group(1) for m in marks] not in ([], [START.encode(), END.encode()]):
        return BROKEN
    lines = [f"- {r['rule']}" for r in rules if r["status"] == "applied" and r["where"] == EVERY]
    lessons = "\n".join([START, HEADING, *lines, END]).encode()
    new, keep = text, st
    if marks and lines:
        new = text[: marks[0].start()] + lessons + text[marks[1].end() :]
    elif marks:
        head, rest = text[: marks[0].start()], text[marks[1].end() :].removeprefix(b"\n")
        lead = st.get("lead", "").encode()
        if hashlib.sha256(head).hexdigest() == st.get("above"):  # all above as this app left it: the lead is its own
            head = head[: len(head) - len(lead[-1:] if rest else lead)]  # a line below keeps the newline it needs
        new, keep = head + rest, {}
    elif lines:  # after one blank line, and first a newline if the file doesn't end with one
        lead = b"" if not text else b"\n" if text.endswith(b"\n") else b"\n\n"
        new = text + lead + lessons + b"\n"
        keep = {"lead": lead.decode(), "above": hashlib.sha256(text + lead).hexdigest(), "created": old is None}
    if new == text:
        return None
    if old is not None and not os.access(f, os.W_OK):  # os.replace would put a new file over it all the same
        return READ_ONLY
    tmp = f.with_name(f".{f.name}.{uuid.uuid4().hex}.tmp")
    try:
        if old is not None:
            paths.backups_dir().mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, paths.backups_dir() / datetime.datetime.now().strftime("CLAUDE-%Y%m%d-%H%M%S-%f.md"))
        if not new and st.get("created"):  # this app made the file, and nothing else was put in it
            f.unlink()
        else:
            f.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600 if old is not None else 0o666)
            with os.fdopen(fd, "wb") as out:  # private until it holds the text, then the old file's mode
                out.write(new)
                if old is not None:
                    os.fchmod(fd, stat.S_IMODE(f.stat().st_mode))
            os.replace(tmp, f)  # the old file, until the new one takes its place whole
    except OSError as e:
        tmp.unlink(missing_ok=True)
        return unchanged("written", e)
    dump("claude-md.json", keep)
    return None


def archive(slug: str) -> None:
    """Least destructive delete: move the playbook out of ~/.claude/skills, keep a copy."""
    dest = paths.playbooks_dir() / "archive" / f"{slug}-{int(time.time())}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(paths.skills_dir() / slug), str(dest))


LEARNED = "## Learned from runs"
CHANGES: dict[str, Any] = {
    "type": "object",
    "required": ["changes"],
    "properties": {
        "changes": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["playbook", "rules", "reason"],
                "properties": {
                    "playbook": {"type": "string"},
                    "description": {"type": "string"},
                    "rules": {"type": "string"},
                    "reason": {"type": "string"},
                },
            },
        },
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["text"],
                "properties": {"text": {"type": "string"}, "space": {"type": "string"}, "topic": {"type": "string"}},
            },
        },
    },
}
FACTS_MAX = 5


def generated(slug: str) -> bool:
    """A skill this app re-writes on Install (a workflow's or a watcher's) or from the glossary.
    A meeting can't change it: the next Install would undo the change."""
    return paths.run_spec(slug).exists() or slug == "team-terms"


def with_rules(text: str, rules: str) -> str:
    """text with rules added at the end of its 'Learned from runs' section (made at the end if missing). Only adds
    lines it doesn't have yet: every word already there stays, and a skill made by hand stays one (no marker)."""
    lines = text.rstrip("\n").split("\n")
    new = [r for r in dict.fromkeys(rules.split("\n")) if r.strip() and r.strip() not in {ln.strip() for ln in lines}]
    if not new:
        return text
    if LEARNED not in lines:
        lines += ["", LEARNED]
    i = lines.index(LEARNED) + 1
    while i < len(lines) and not lines[i].startswith("## "):
        i += 1
    while not lines[i - 1].strip():  # after the section's last line, before the blank lines that end it
        i -= 1
    lines[i:i] = new
    return "\n".join(lines) + "\n"


def learned_rules(text: str) -> list[str]:
    """The '- ' lines of a playbook's 'Learned from runs' section."""
    lines, out = text.split("\n"), list[str]()
    i = lines.index(LEARNED) + 1 if LEARNED in lines else len(lines)
    while i < len(lines) and not lines[i].startswith("## "):
        if lines[i].strip().startswith("- "):
            out.append(lines[i].strip())
        i += 1
    return out


def team_rules(wf: str) -> list[str]:
    """The rules a person approved from this workflow's team meetings, read now from the playbooks they went
    into (an edit there wins). Every step of its runs gets them: its agents run restricted, without skills."""
    done = {p["targets"][0] for p in load("proposals.json", []) if p.get("wf") == wf and p.get("status") == "applied"}
    return list(
        dict.fromkeys(
            r
            for s in sorted(done)
            if (paths.skills_dir() / s / "SKILL.md").exists()
            for r in learned_rules((paths.skills_dir() / s / "SKILL.md").read_text(errors="replace"))
        )
    )


def new_skill(slug: str, desc: str) -> str:
    d = desc.replace("\\", "/").replace('"', "'")
    return f'---\nname: {slug}\ndescription: "{d}"\n---\n\n{MARK}\n'


def meeting_notes(
    wf: str, key: str, said: Sequence[Sequence[str]], run: str = "", board_text: str = "", numbers: str = ""
) -> tuple[list[dict[str, Any]], list[str]]:
    """A team meeting's notes, in one note-taker call -> playbook changes that wait for a person (Playbooks ->
    Changes from team meetings), each adding rules to one installed playbook or starting a new one; and facts
    worth keeping, saved into the knowledge store at once. Returns the changes and the facts saved."""
    cands = [x for x in list_skills() if not generated(x["slug"])]
    res = claude(
        f"Notes from the team meeting after the {wf} run on {key or '(no ticket)'}:\n"
        + "\n".join(f"- {w}: {t}" for w, t in said)
        + f"\n\nWhat each step of the run did (the end of its reply):\n{run or '(not recorded)'}"
        + f"\n\nWhat the team posted on the board:\n{board_text or '(nothing posted)'}"
        + f"\n\nThis task's numbers:\n{numbers or '(not measured)'}"
        + "\n\nRules this team already has (don't propose them again):\n"
        + ("\n".join(team_rules(wf)) or "(none)")
        + "\n\nInstalled playbooks (slug: when to use it):\n"
        + ("\n".join(f"- {x['slug']}: {x['description'][:150]}" for x in cands) or "(none)")
        + "\n\nTurn the lessons into playbook changes. Each change adds rules ('- ' lines) to ONE playbook: an "
        "installed one (by its slug), or a new one (a short new slug, and a one-line description of when to "
        "use it). Only lessons the step record above backs up: drop a claim it doesn't show. "
        "No change if nothing was learned."
        "\n\nAlso list up to 5 facts worth keeping for later tasks: things this run measured or found (a table's "
        "size, a slow query, why a step took long). Only facts the step record or the board shows. Give each a "
        "space (like database, ci, service) and a topic.",
        system=ONLY_JSON,
        schema=CHANGES,
        tag="note-taker",
    )
    # playbook slug -> its rules, reasons and description: two changes to one playbook become one
    by: dict[str, dict[str, Any]] = {}
    for c in (res or {}).get("changes") or []:
        s = slugify(c.get("playbook"))
        rules = "\n".join(
            "- " + t.strip().lstrip("-*• ").strip()
            for t in (c.get("rules") or "").replace(MARK, "").splitlines()
            if t.strip(" -*•")
        )
        f = paths.skills_dir() / s / "SKILL.md"
        why = (
            "it names no playbook"
            if not (c.get("playbook") or "").strip()
            else "it has no rules"
            if not rules
            else "this app writes that playbook from a workflow or watcher"
            if generated(s)
            else "that folder was made outside this app"
            if not f.exists() and not skill_owned(s)
            else ""
        )
        if why:
            log(f"not offered, {why}: {c.get('playbook')!r}: {c.get('reason', '')}")
            continue
        b = by.setdefault(s, {"rules": [], "reasons": [], "description": c.get("description") or c.get("reason") or s})
        b["rules"].append(rules)
        b["reasons"].append(c.get("reason") or "")
    rows: list[dict[str, Any]] = []
    for s, b in by.items():
        f = paths.skills_dir() / s / "SKILL.md"
        old = f.read_text(errors="replace") if f.exists() else ""
        desc = "".join(ch for ch in " ".join(b["description"].split()) if ch.isprintable())[:200]
        rules = "\n".join(b["rules"])
        new = with_rules(old or new_skill(s, desc), rules)
        if old and new == old:
            log(f"not offered, {s} already has these rules")
            continue
        rows.append(
            {
                "id": f"{int(time.time())}-{wf}-{key}-{uuid.uuid4().hex[:8]}",
                "action": "learn",
                "targets": [s],
                "new": not old,
                "wf": wf,
                "base": hashlib.sha256(old.encode()).hexdigest(),
                "rules": rules,
                "description": desc,
                "reason": "; ".join(r for r in b["reasons"] if r),
                "from": f"{wf} {key}".strip(),
                "talk": said,
                "status": "open",
                "at": now(),
                "diff": "\n".join(difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=2)),
            }
        )
    change("proposals.json", [], lambda ps: ps.extend(rows))
    for p in rows:
        log(f"for you to approve in Playbooks: {'new playbook ' if p['new'] else ''}{p['targets'][0]}: {p['reason']}")
    return rows, save_facts((res or {}).get("facts") or [], wf, key)


def meeting_changes(wf: str, key: str, said: Sequence[Sequence[str]], run: str = "") -> list[dict[str, Any]]:
    """meeting_notes without the board and the numbers: its playbook changes."""
    return meeting_notes(wf, key, said, run)[0]


def save_facts(facts: Sequence[Mapping[str, Any]], wf: str, key: str) -> list[str]:
    """A meeting's facts -> the shared knowledge store, with no approval: a fact changes no agent's rules.
    At most FACTS_MAX, each cut to 500 characters; one already stored word for word is skipped."""
    saved: list[str] = []
    for f in facts:
        if len(saved) == FACTS_MAX:
            break
        text = "".join(ch for ch in " ".join(str(f.get("text") or "").split()) if ch.isprintable())[:500]
        if not text:
            continue
        meta = {
            "space": slugify(f.get("space"), "unfiled"),
            "topic": slugify(f.get("topic"), "general"),
            "source": "meeting",
            "ref": f"{wf} {key}".strip(),
        }
        try:  # a locked or full database loses this fact, never the meeting's outcome
            # every entry, unranked: recall ranks by meaning or recency, and a copy saved before an embedder came
            # has no vector, so a query could miss it, as could a top few that newer entries fill
            if any(r["text"] == text for r in memory.recall(knowledge.SCOPE, "", k=10**6, kinds=["index"])["results"]):
                continue
            memory.remember(knowledge.SCOPE, text, meta, kind="index")
        except Exception as e:
            log(f"fact not saved ({e}): {text}")
            continue
        saved.append(text)
        log(f"fact saved for later tasks: {text}")
    return saved


def learn(p: dict[str, Any], by: str = "meeting") -> str | None:
    """Approve a meeting's change, or a rule a discovery run offered: write exactly the diff the person saw. Refused
    if the playbook changed since, as the diff would no longer be what gets written. Returns an error, or None."""
    s = p["targets"][0]
    f = paths.skills_dir() / s / "SKILL.md"
    if generated(s):
        return f"{s} is written by this app from a workflow or watcher: change it there"
    if not f.exists() and not skill_owned(s):
        return f"~/.claude/skills/{s}/ holds files made outside this app"
    old = f.read_text(errors="replace") if f.exists() else ""
    if hashlib.sha256(old.encode()).hexdigest() != p.get("base"):
        return f"{s} changed after this {by}, so this isn't the change shown here. Dismiss it: a later {by} can propose it again"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(with_rules(old or new_skill(s, p.get("description") or s), p["rules"]))
    return None


def act(action: str, ident: str) -> dict[str, Any]:
    """install / discard a draft, add / drop a term, apply / dismiss a pruning proposal, apply / dismiss / remove a
    one-line rule."""
    with locked():
        return _act(action, ident)


def _act(action: str, ident: str) -> dict[str, Any]:
    drafts, terms, props = load("drafts.json", {}), load("terms.json", []), load("proposals.json", [])
    if action in ("install", "discard"):
        d = drafts.get(ident)
        if not d or d["status"] not in ("ready", "needs review"):
            return {"ok": False, "error": "no such draft"}
        if action == "install":
            if not skill_owned(ident):
                return {"ok": False, "error": f"~/.claude/skills/{ident}/ already holds a skill made outside this app"}
            (paths.skills_dir() / ident).mkdir(parents=True, exist_ok=True)
            f = paths.skills_dir() / ident / "SKILL.md"
            kept = "\n".join(learned_rules(f.read_text(errors="replace"))) if f.exists() else ""  # approved rules stay
            f.write_text(with_rules((paths.playbooks_dir() / "drafts" / ident / "SKILL.md").read_text(), kept))
            d.update(status="installed", installed_at=now(), again=[])  # its mistake is counted from now on
        else:
            d["status"] = "discarded"
        dump("drafts.json", drafts)
        return {"ok": True}
    if action in ("add-term", "drop-term"):
        t = next((x for x in terms if x["id"] == ident and x["status"] == "proposed"), None)
        if not t:
            return {"ok": False, "error": "no such term"}
        t["status"] = "added" if action == "add-term" else "dropped"
        if action == "add-term":
            try:
                write_glossary(terms)
            except ValueError as e:
                return {"ok": False, "error": str(e)}
        dump("terms.json", terms)
        return {"ok": True}
    if action in ("apply", "dismiss"):
        p = next((x for x in props if x["id"] == ident and x["status"] == "open"), None)
        if not p:
            return {"ok": False, "error": "no such proposal"}
        if action == "apply" and p["action"] == "learn":
            err = learn(p)
            if err:
                return {"ok": False, "error": err}
        elif action == "apply":
            if not all(
                MARK in (paths.skills_dir() / t / "SKILL.md").read_text(errors="replace")
                for t in p["targets"]
                if (paths.skills_dir() / t / "SKILL.md").exists()
            ):
                return {"ok": False, "error": "a target isn't a playbook this app made"}
            keep, drop = (p["targets"][0], p["targets"][1:]) if p["action"] != "delete" else (None, p["targets"])
            if keep:  # rules a person approved, in any playbook merged here, stay
                kept = "\n".join(
                    r
                    for t in p["targets"]
                    if (paths.skills_dir() / t / "SKILL.md").exists()
                    for r in learned_rules((paths.skills_dir() / t / "SKILL.md").read_text(errors="replace"))
                )
                (paths.skills_dir() / keep / "SKILL.md").write_text(with_rules(skill_text(p["text"], keep), kept))
            for s in drop:
                if (paths.skills_dir() / s).exists():
                    archive(s)
                if s in drafts:
                    drafts[s]["status"] = f"merged into {keep}" if keep else "pruned"
            dump("drafts.json", drafts)
        p["status"] = "applied" if action == "apply" else "dismissed"
        dump("proposals.json", props)
        return {"ok": True}
    if action in ("apply-rule", "dismiss-rule", "remove-rule"):
        rules = load("rules.json", [])
        want = "applied" if action == "remove-rule" else "proposed"
        r = next((x for x in rules if x["id"] == ident and x["status"] == want), None)
        if not r or (action == "remove-rule" and r["where"] != EVERY):  # a playbook's rule is in that playbook
            return {"ok": False, "error": "no such rule"}
        r["status"] = {"apply-rule": "applied", "dismiss-rule": "dismissed", "remove-rule": "removed"}[action]
        err = None
        if action == "apply-rule":
            r["applied_at"] = now()
        if action == "apply-rule" and r["where"] != EVERY:
            s = r["where"]
            err = (
                learn({"targets": [s], "base": r.get("base"), "rules": f"- {r['rule']}"}, by="discovery run")
                if made_here(s)
                else f"{s} is gone, or is no longer a playbook this app made, so the rule was not added"
            )
            if not err:  # this Apply is not an edit made elsewhere: rules offered with this one stay applicable
                after = hashlib.sha256((paths.skills_dir() / s / "SKILL.md").read_text(errors="replace").encode())
                for x in rules:
                    if x["status"] == "proposed" and x["where"] == s and x.get("base") == r.get("base"):
                        x["base"] = after.hexdigest()
        elif action != "dismiss-rule":
            err = write_lessons(rules)
        if err:
            return {"ok": False, "error": err}
        dump("rules.json", rules)
        return {"ok": True}
    return {"ok": False, "error": f"unknown action {action}"}


# how a workflow step's agent finds and reads a library playbook, as it runs with Bash and no Skill tool
READ_COMMAND = "ai-fact playbooks read"
SEARCH_COMMAND = "ai-fact playbooks search"
USAGE = "usage: ai-fact playbooks discover | prune | search <words...> | read [<factory> <KEY or -> <step>] <slug>"


def read_command(slug: str, key: str, step: int) -> str:
    """The read command of a task's step, + a playbook's slug: cleaned as board.post_command cleans its names, so
    a ticket key cannot widen the rule built from it."""
    s, k = paths.clean_names(slug, key)
    return f"{READ_COMMAND} {s} {k or '-'} {step}"


def record_read(slug: str, key: str, step: int, playbook: str) -> None:
    """One line of logs/playbook-reads.jsonl: which step of which task read which playbook."""
    s, k = paths.clean_names(slug, key)
    line = {"at": now(), "factory": s, "key": k, "step": step, "who": board._who(s, step), "playbook": playbook}
    f = paths.playbook_reads()
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a") as fh:
        fh.write(json.dumps(line) + "\n")


def main(argv: list[str] | None = None) -> None:
    jobs = {"discover": discover, "prune": prune}
    args = sys.argv[1:] if argv is None else argv
    cmd = args[0] if args else ""
    # search and read before the job lock: a discovery run can hold it for many minutes
    if cmd == "search" and len(args) > 1:
        from ai_fact import library  # here, not at the top: library imports this module

        found = library.search(" ".join(args[1:]), 10)
        for x in found:
            print(f"{x['slug']}\t{x['name']}\t{x['description'][:150]}")
        if not found:
            print("no playbook fits those words")
        return
    if cmd == "read" and len(args) in (2, 5):
        from ai_fact import library

        try:
            step = int(args[3]) if len(args) == 5 else 0
        except ValueError:
            sys.exit("step must be a number")
        try:
            text = library.read(args[-1])
        except library.NotFound as e:
            sys.exit(str(e))
        if len(args) == 5:
            try:
                record_read(args[1], args[2], step, args[4])
            except Exception as e:  # a read the log missed is still a read: the agent gets its playbook
                print(f"(could not record this read: {e})", file=sys.stderr)
        sys.stdout.write(text)
        return
    if cmd not in jobs:
        sys.exit(USAGE)
    with locked("job"):
        try:
            jobs[cmd]()
        except RuntimeError as e:  # claude failed: one plain line, not a traceback
            sys.exit(f"stopped: {e}")
