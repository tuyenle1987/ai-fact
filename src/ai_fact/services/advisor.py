"""The advisor, the person next to the Main Hall: is Claude Code installed and signed in, its official installer, its
sign-in, and a setup chat in one Claude Code session of the advisor's own. Of `claude auth status` only loggedIn is
read: the rest names the account, so none of it is returned, logged or stored."""

import collections
import contextlib
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import threading
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ai_fact import board, claude, memory, paths, playbooks
from ai_fact.services import chats
from ai_fact.services import state as saved
from ai_fact.services.names import page_slug

# Claude Code's official install for macOS and Linux (code.claude.com/docs/en/setup). Nothing the page sends reaches it.
INSTALLER = ["bash", "-o", "pipefail", "-c", "curl -fsSL https://claude.ai/install.sh | bash"]
INSTALL_TIMEOUT = 900  # seconds: on a Mac it downloads a binary of about 340 MB, which takes minutes on a slow line
LOGIN_TIMEOUT = 600  # seconds a sign-in waits for the browser before it is stopped
AUTH_TIMEOUT = 15  # seconds for `claude auth status`
INSTALLING = threading.Lock()  # held while the installer runs: one install at a time
SIGNING_IN = threading.Lock()  # held while `claude auth login` runs: one sign-in at a time
TALKING = threading.Lock()  # one turn at a time: two resuming one session at once would fork its history
ASKING: dict[str, str] = {}  # while a turn runs, its question, under "q"
FAILED: dict[str, str] = {}  # the last turn, when it failed: its question ("q") and the error it answered ("error")
GUARD = threading.Lock()  # held to read or change ASKING and to add to the chat, so no read sees a question in both
Q_MAX = 4000  # characters in a question
HISTORY = 50  # messages GET /api/advisor and GET /api/advisor/chat return
SCOPE = "__advisor__"  # the advisor's scope in the memory table, as "__system__" is the system index's
NOT_INSTALLED = "Claude Code is not installed: the advisor next to the Main Hall installs it."
UNKNOWN_OPTION = "error: unknown option '"  # what Claude Code prints, exiting 1, for an option it does not know
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")  # a colour or cursor code in the installer's output


class Busy(Exception):
    """An install, a sign-in or a chat turn is already running: the route answers 409."""


# ---------- is Claude Code ready ----------


def can_install() -> bool:
    """Where the installer runs: it is Claude Code's install for macOS and Linux."""
    return platform.system() in ("Darwin", "Linux")


def status() -> dict[str, Any]:
    """Installed (its --version ran), that version, signed in, what is running, and the chat so far (so_far())."""
    version = _version()
    return {
        "canInstall": can_install(),
        "installed": version is not None,
        "version": version,
        "loggedIn": version is not None and _logged_in(),
        "installing": INSTALLING.locked(),
        "signingIn": SIGNING_IN.locked(),
        **so_far(),
    }


def so_far() -> dict[str, Any]:
    """The chat's history, the question a turn is answering now (asking; None when none) and the last turn's question
    and error when it failed (failed; None when not), read under GUARD. Runs no claude, so the page may poll it while
    a turn runs."""
    with GUARD:
        return {"history": history(), "asking": ASKING.get("q"), "failed": dict(FAILED) or None}


def _version() -> str | None:
    """The installed Claude Code's version, asked each time: an install or an update may have just changed it."""
    return claude.installed_version()


def _logged_in() -> bool:
    """True only for a JSON object with "loggedIn": true and exit 0: any failure or other output is signed out."""
    try:
        r = claude.auth_status(timeout=AUTH_TIMEOUT)
        doc = json.loads(r.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return False
    return r.returncode == 0 and isinstance(doc, dict) and doc.get("loggedIn") is True


def history(n: int = HISTORY) -> list[dict[str, str]]:
    """The chat's last n messages, oldest first, cleaned. A torn or garbled line is skipped."""
    return chats.read(paths.advisor_log(), n)


# ---------- installing it ----------


def install() -> dict[str, Any]:
    """Claude Code's official installer, when Claude Code is missing: on macOS and Linux only, one at a time,
    stopped after INSTALL_TIMEOUT. ok, the last lines it printed, and the status after it."""
    if not can_install():
        raise ValueError(
            "The advisor installs Claude Code on macOS and Linux only. "
            "Elsewhere, install it as https://code.claude.com/docs/en/setup says."
        )
    if not INSTALLING.acquire(blocking=False):
        raise Busy("Claude Code is already being installed: wait for it to finish")
    try:
        rc, log = (0, "Claude Code is already installed.") if _version() is not None else _run_installer()
    finally:
        INSTALLING.release()
    now = status()  # after the release, so it says no install is running
    return {"ok": rc == 0 and now["installed"], "log": log, "status": now}


def _run_installer() -> tuple[int | None, str]:
    """Its own process group, so a timeout stops curl and the script it feeds, not only the shell."""
    p = subprocess.Popen(
        INSTALLER,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        cwd=claude.workdir(),
        start_new_session=True,
    )
    try:
        out, _ = p.communicate(timeout=INSTALL_TIMEOUT)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        out, _ = p.communicate()
        return None, _tail(out, f"(stopped: the installer ran over {INSTALL_TIMEOUT} seconds)")
    return p.returncode, _tail(out)


def _tail(out: bytes, note: str = "", n: int = 20) -> str:
    """The last n lines printed, as a terminal would leave them (a line redrawn with \\r shows its last state),
    without colour codes, then the note."""
    text = board.clean(out.decode("utf-8", "replace"))
    lines = [ANSI.sub("", ln.rstrip("\r").rsplit("\r", 1)[-1]).rstrip() for ln in text.split("\n")]
    return "\n".join([ln for ln in lines if ln.strip()][-n:] + ([note] if note else []))


# ---------- signing in ----------


def login() -> dict[str, bool]:
    """Starts `claude auth login`, which opens Claude's sign-in page in the browser, and answers at once: started is
    false when already signed in, so nothing ran. Stopped after LOGIN_TIMEOUT."""
    if _version() is None:
        raise ValueError(NOT_INSTALLED)
    if not SIGNING_IN.acquire(blocking=False):
        raise Busy("a sign-in is already running: finish it in the browser page it opened")
    started = False
    try:
        if not _logged_in():
            p = claude.start_login()
            threading.Thread(target=_end_login, args=(p, LOGIN_TIMEOUT), daemon=True).start()
            started = True
    finally:
        if not started:
            SIGNING_IN.release()
    return {"started": started}


def _end_login(p: subprocess.Popen[bytes], limit: float) -> None:
    """Waits for the sign-in to end, or stops it at the limit, then lets the next one start."""
    try:
        p.wait(timeout=limit)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
    finally:
        SIGNING_IN.release()


# ---------- the chat ----------


def chat(q: Any) -> dict[str, Any]:
    """One turn: this setup's snapshot, what the advisor recalls and the question to its session; both messages go
    into the chat log, and the question with the answer's start into its memory. A blank question, or one over Q_MAX,
    is refused (a 400) before anything runs or is written."""
    text = board.clean(q if isinstance(q, str) else "").strip()
    if not text:
        raise ValueError("type a question first")
    if len(text) > Q_MAX:
        raise ValueError(f"a question is at most {Q_MAX} characters")
    if not shutil.which(paths.claude_bin()):
        return {"error": NOT_INSTALLED}
    if not TALKING.acquire(blocking=False):
        raise Busy("the advisor is still answering the last question")
    said: dict[str, Any] = {}
    try:
        with GUARD:
            ASKING["q"] = text
            FAILED.clear()
        said = _turn(text)
    except Exception as e:  # the request answers with it, and a box reopened meanwhile shows it too
        said = {"error": str(e) or type(e).__name__}
        raise
    finally:
        with GUARD:  # a box opened while the turn ran reads its error as asking ends, as the request gets it
            ASKING.clear()
            if "error" in said:
                FAILED.update(q=text, error=said["error"])
        TALKING.release()
    return said


def clear() -> dict[str, bool]:
    """Deletes the chat, the session id and the advisor's memory, so the next question begins a new session and no
    prompt recalls what was cleared. Busy while a turn runs, whose answer and session would be saved after them."""
    with GUARD:  # as a turn sets its question: it is either running (Busy) or starts after, with no session
        if ASKING:
            raise Busy("the advisor is still answering the last question")
        memory.forget(SCOPE)  # first: if index.db will not delete it, the Clear fails with nothing deleted
        paths.advisor_log().unlink(missing_ok=True)
        paths.advisor_session_file().unlink(missing_ok=True)
        FAILED.clear()
    return {"ok": True}


def _turn(q: str) -> dict[str, Any]:
    """The session is saved only once a turn it began answers, so a failed first turn leaves no id behind."""
    version = _version()
    prompt, context = f"{snapshot(version)}\n\n{_recalled(q)}The person says:\n{q}", context_file()
    sid = _session()
    create = sid is None
    sid = sid or str(uuid.uuid4())
    try:
        rc, out = claude.advisor_turn(prompt=prompt, context=context, session_id=sid, create=create, version=version)
        if rc != 0 and UNKNOWN_OPTION in out:  # a new session would not know that option either
            name = f"Claude Code {version}" if version else "Claude Code"
            return {"error": f"{name} is too old for the advisor: update it with claude update, then ask again"}
        if rc != 0 and not create:  # its session may be gone (deleted, or made elsewhere): begin a new one
            sid, create = str(uuid.uuid4()), True
            rc, out = claude.advisor_turn(
                prompt=prompt, context=context, session_id=sid, create=create, version=version
            )
    except FileNotFoundError:
        return {"error": NOT_INSTALLED}
    except subprocess.TimeoutExpired:
        return {"error": "the advisor took too long to answer: ask again"}
    answer = board.clean(out).strip()
    if rc != 0 or not answer:
        return {"error": "the advisor could not answer" + (f": {answer[:300]}" if answer else "")}
    if create:
        _save_session(sid)
    with GUARD:  # in one hold: no read sees the question both asked and in the chat, or the answer before its memory
        with contextlib.suppress(Exception):  # wrapped, as the recall is: see _recalled
            memory.remember(SCOPE, f"Q: {q} — A: {answer[:300]}", {}, kind="qa")
        ASKING.clear()
        chats.append(paths.advisor_log(), [("you", q), ("advisor", answer)])
    return {"answer": answer}


def _recalled(q: str) -> str:
    """Up to 8 earlier turns that recall finds for q, as the memory block that goes before it; "" when it finds none,
    so the prompt is as it was."""
    rows: list[dict[str, Any]] = []
    # Both this recall and the save after an answer are wrapped, unlike an agent's recall: the advisor is what helps
    # fix a broken install, so it must answer even when index.db is broken.
    with contextlib.suppress(Exception):
        rows = memory.recall(SCOPE, q, k=8)["results"]
    lines = "\n".join(f"- [{r['at']}] {r['text']}" for r in rows)
    return f"This is your memory of earlier conversations with this person:\n{lines}\n\n" if rows else ""


def _session() -> str | None:
    """The saved session id; None (a new session) when the file is missing, not JSON or not {"id": <uuid>}."""
    try:
        return str(uuid.UUID(json.loads(paths.advisor_session_file().read_text())["id"]))
    except (OSError, ValueError, LookupError, TypeError, AttributeError):
        return None


def _save_session(sid: str) -> None:
    f = paths.advisor_session_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps({"id": sid}))
    os.replace(tmp, f)  # a reader sees the old id or the new one, never half


# ---------- what the advisor knows about ai-fact ----------


def context_file() -> Path:
    """What the advisor appends to its system prompt, as one file in the data dir: its guide, then ai-fact's README,
    then the architecture notes, each under a heading. Rewritten only when that text changed. A doc this install
    lacks is left out, so the advisor answers with what it has."""
    readme, architecture = paths.own_docs()
    parts = []
    for heading, doc in (
        ("Your guide (advisor.md)", paths.advisor_guide()),
        ("ai-fact's README (README.md)", readme),
        ("ai-fact's architecture notes (docs/ARCHITECTURE.md)", architecture),
    ):
        try:
            body = doc.read_text().strip()
        except OSError:
            continue
        parts.append(f"# {heading}\n\n{body}\n")
    text, f = "\n".join(parts), paths.advisor_context()
    if not f.exists() or f.read_text() != text:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f".{f.name}.{os.getpid()}.{threading.get_ident()}")  # per writer, as claude.env()'s shim
        tmp.write_text(text)
        os.replace(tmp, f)  # a reader sees the old file or the new one, never half
    return f


# ---------- what the advisor is told about this setup ----------


def snapshot(version: str | None) -> str:
    """This setup in under 1,500 characters: Claude Code, the saved config's counts, what is installed, the
    connectors with a target by name only, and whether each setting is set. Never a connector's target or note, a
    setting's value, a login, a host, a path or a file's text."""
    claude_line = f"{version}, {'signed in' if _logged_in() else 'not signed in'}" if version else "not installed"
    doc = saved.load()
    doc = doc if isinstance(doc, dict) else {}
    watchers, hand, tasks, conns = (_records(doc, k) for k in ("playbooks", "skills", "tasks", "connectors"))
    installed_watchers = [w.get("name") for w in watchers if paths.exists(paths.run_spec(page_slug(w.get("name"))))]
    drafts = playbooks.load("drafts.json", {})  # what discovery drafted; a person installs them in Playbooks
    found = [s for s, d in (drafts.items() if isinstance(drafts, dict) else []) if _installed(d)]
    found += [k.get("name") for k in hand if paths.exists(paths.skills_dir() / page_slug(k.get("name")) / "SKILL.md")]
    ready = [c.get("name") or c.get("type") for c in conns if _one_line(c.get("target"), 200)]
    states = collections.Counter(_one_line(t.get("status"), 20) or "no status" for t in tasks)
    saved_note = "" if paths.config_file().exists() else " (nothing saved yet: the starter examples)"
    return "\n".join(
        [
            "Current setup, read by ai-fact just now:",
            f"- Claude Code: {claude_line}",
            f"- Saved config{saved_note}: {len(watchers)} watchers, {len(hand)} playbooks written by hand, "
            f"{len(_records(doc, 'agents'))} agents, {len(_records(doc, 'workflows'))} workflows, {len(tasks)} tasks"
            + (" (" + ", ".join(f"{n} {s}" for s, n in sorted(states.items())[:5]) + ")" if tasks else ""),
            f"- Watchers installed: {_names(installed_watchers)} ({len(watchers) - len(installed_watchers)} not)",
            f"- Playbooks installed: {_names(found)}",
            f"- Connectors set up (a target filled in): {_names(ready)} ({len(conns) - len(ready)} not)",
            f"- Ticket link base: {_set(doc.get('trackerBase'))}",
            f"- Time zone: {_set(doc.get('timeZone'))}",
        ]
    )


def _set(x: Any) -> str:
    """Whether a setting is filled in: its value may name a host, so it is never sent."""
    return "set" if _one_line(x, 1) else "not set"


def _installed(draft: Any) -> bool:
    return isinstance(draft, dict) and draft.get("status") == "installed"


def _records(doc: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """doc[key]'s objects: a hand-edited config may hold anything there."""
    v = doc.get(key)
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _one_line(x: Any, n: int) -> str:
    """x cleaned onto one line and cut to n characters; "" for anything but text."""
    return " ".join(board.clean(x).split())[:n] if isinstance(x, str) else ""


def _names(items: Iterable[Any], most: int = 6) -> str:
    """Up to `most` names of up to 30 characters, then how many more; "none" for none."""
    names = [s for s in (_one_line(x, 30) for x in items) if s]
    more = f" and {len(names) - most} more" if len(names) > most else ""
    return ", ".join(names[:most]) + more if names else "none"
