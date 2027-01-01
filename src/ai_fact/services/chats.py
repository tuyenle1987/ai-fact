"""A chat in the page's chat box, kept as one {who, text, at} JSON line per message: the advisor's
(paths.advisor_log) and each agent's (paths.chat_log) are read and written here."""

import datetime
import json
import os
from collections.abc import Iterable
from pathlib import Path

from ai_fact import board


def read(f: Path, n: int) -> list[dict[str, str]]:
    """The chat's last n messages, oldest first, cleaned. A torn or garbled line is skipped."""
    try:
        data = f.read_bytes()
    except OSError:
        return []
    out = []
    for ln in data.splitlines():
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        if isinstance(rec, dict) and isinstance(rec.get("who"), str) and isinstance(rec.get("text"), str):
            at = rec.get("at")
            at = " ".join(board.clean(at).split())[:40] if isinstance(at, str) else ""
            out.append({"who": board.clean(rec["who"]), "text": board.clean(rec["text"]), "at": at})
    return out[-n:]


def append(f: Path, messages: Iterable[tuple[str, str]]) -> None:
    """One line per message, after a newline when the last line was torn, so no line swallows the next."""
    at = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    lines = "".join(json.dumps({"who": who, "text": text, "at": at}) + "\n" for who, text in messages)
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "ab+") as fh:
        if fh.seek(0, os.SEEK_END):
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":
                fh.write(b"\n")
        fh.write(lines.encode())
