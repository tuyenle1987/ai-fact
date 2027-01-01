"""This machine and Claude Code itself: how many agents fit, and the usage meters Claude Code's /usage prints."""

import json
import os
import re
import subprocess
import threading
import time
from typing import Any

from ai_fact import claude, playbooks

USAGE = threading.Lock()  # one /usage read at a time
METER = re.compile(r"^(Current [^:\n]+): (\d+)% used(.*)$", re.M)


def limits() -> dict[str, Any]:
    """Cap how many agents can exist, from this machine's CPU + RAM (agents can each
    spawn a claude session)."""
    cores = os.cpu_count() or 2
    memgb = None
    try:
        memgb = round(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / (1024**3))
    except Exception:
        try:
            memgb = round(int(subprocess.check_output(["sysctl", "-n", "hw.memsize"])) / (1024**3))
        except Exception:
            memgb = None
    return {"cores": cores, "memGB": memgb, "maxAgents": max(2, min(cores * 2, memgb or 4))}


def parse_usage(text: str) -> list[dict[str, Any]]:
    """The meters in Claude Code's /usage text: label, % used and reset time, as it prints them."""
    return [
        {
            "label": label,
            "used": int(pct),
            "resets": next(
                (re.sub(r" \(.*\)$", "", p.strip()) for p in rest.split("·") if p.strip().startswith("resets")), ""
            ),
        }
        for label, pct, rest in METER.findall(text)
    ]


def usage() -> dict[str, Any]:
    """The usage meters from Claude Code's own /usage command: the numbers its usage panel shows.
    /usage is local (no model call, $0, ~3s); the haiku flags only matter if that ever changes.
    Read at most once a minute, only while a page asks. A failed read keeps the last reading and its time."""
    u: dict[str, Any] = playbooks.load("usage.json", {})
    if time.time() - u.get("tried", 0) > 55 and USAGE.acquire(blocking=False):
        t = time.time()
        try:
            r = claude.read_usage()
            meters = parse_usage(json.loads(r.stdout).get("result") or "")
            u = {"meters": meters, "checked": t, "tried": t} if meters else dict(u, tried=t)
        except Exception:  # no claude, logged out, offline: keep the last reading
            u = dict(u, tried=t)
        finally:
            playbooks.dump("usage.json", u)
            USAGE.release()
    return u
