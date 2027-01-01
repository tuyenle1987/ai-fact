"""GET /api/board, a task's board with its numbers so far, and POST /api/board, a person's post from the page."""

import datetime
import json
import subprocess
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ai_fact import board, paths, taskstats
from tests.conftest import Sandbox
from tests.integration.api_client import page_client
from tests.integration.helpers import AI_FACT


@pytest.fixture
def api() -> Iterator[TestClient]:
    with page_client() as client:
        yield client


@pytest.fixture(autouse=True)
def installed(sandbox: Sandbox) -> None:
    """w is installed: a person posts only to the board of a factory that is."""
    sandbox.spec("w", {"kind": "workflow", "steps": [{"who": "a1", "name": "dev", "do": "fix"}]})


def times(*minutes: int) -> list[str]:
    """Times this many minutes after a start three hours ago, as the orchestrator writes them."""
    start = datetime.datetime.now().astimezone().replace(microsecond=0) - datetime.timedelta(hours=3)
    return [(start + datetime.timedelta(minutes=m)).isoformat() for m in minutes]


def progress(*lines: tuple[str, int, str, str]) -> None:
    """Progress lines (at, step, who, status) of w PROJ-8, as the orchestrator writes them."""
    f = paths.progress_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a") as fh:
        for at, step, who, status in lines:
            line = {"slug": "w", "key": "PROJ-8", "step": step, "who": who, "status": status, "at": at}
            fh.write(json.dumps(line | {"from": "orchestrator"}) + "\n")


def posted(at: str, who: str, step: int | None, kind: str, text: str) -> dict[str, Any]:
    """A post on w PROJ-8's board as board.post writes it, at a time the test picks."""
    p = {"at": at, "who": who, "step": step, "kind": kind, "text": text}
    f = paths.board_file("w", "PROJ-8")
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a") as fh:
        fh.write(json.dumps(p) + "\n")
    return p


def last_line(slug: str, key: str) -> dict[str, Any]:
    line: dict[str, Any] = json.loads(paths.board_file(slug, key).read_text().splitlines()[-1])
    return line


# ---------- GET /api/board ----------


def test_the_board_comes_back_oldest_first_with_live_numbers(api: TestClient) -> None:
    t0, t30, t70, t120 = times(0, 30, 70, 120)
    progress((t0, 1, "dev", "running"), (t120, 2, "human", "needs-you"), (t120, 2, "done", "needs-you"))
    posts = [
        posted(t30, "dev", 1, "post", "the orders table has 75M rows"),
        posted(t70, "dev", 1, "step", "opened https://github.com/o/r/pull/12"),
        posted(t120, "person", None, "person", "merging after lunch"),
    ]
    taskstats.save("w", "PROJ-1", {"total_s": 3600, "review_rounds": 1}, started=t0)
    taskstats.save("w", "PROJ-2", {"total_s": 7200, "review_rounds": 3}, started=t0)
    taskstats.save("other", "PROJ-3", {"total_s": 60}, started=t0)  # another factory's
    got = api.get("/api/board?slug=w&key=PROJ-8").json()
    assert (got["slug"], got["key"], got["posts"]) == ("w", "PROJ-8", posts)
    numbers = got["numbers"]
    # the person's turn is still going: it and the total run up to now, three hours after the start
    assert 3 * 3600 <= numbers.pop("total_s") < 3 * 3600 + 60
    assert 3600 <= numbers.pop("waiting_s") < 3600 + 60
    assert numbers == {"step_1_s": 7200, "time_to_pr_s": 4200, "review_rounds": 0}
    assert got["typical"] == {"total_s": 5400, "review_rounds": 2}


def test_a_ticket_with_no_board_is_an_empty_list(api: TestClient) -> None:
    empty = {"slug": "w", "key": "PROJ-1", "posts": [], "numbers": {}, "typical": {}}
    assert api.get("/api/board?slug=w&key=PROJ-1").json() == empty
    assert api.get("/api/board?slug=w&key=").json() == empty | {"key": ""}, "the page sends key= for no ticket"
    assert not paths.logs_dir().exists(), "reading a board never makes one"


def test_a_torn_line_does_not_break_the_board(api: TestClient) -> None:  # Review Focus 2
    t0, t5 = times(0, 5)
    progress((t0, 1, "dev", "running"), (t5, 2, "rev", "running"))
    with open(paths.progress_file(), "a") as fh:
        fh.write('{"slug": "w", "key": "PROJ-8", "at": \n')
    board.post("w", "PROJ-8", "dev", "first", step=1, kind="step")
    hand_edited = {"text": "by hand", "step": "two", "who": ["x"]}
    with open(paths.board_file("w", "PROJ-8"), "ab") as fh:
        fh.write(b'{"text": \n[1, 2]\n\xff\xfe\n{"who": "dev"}\n' + json.dumps(hand_edited).encode() + b'\n{"te')
    board.post("w", "PROJ-8", "rev", "second", step=2, kind="step")
    with open(paths.board_file("w", "PROJ-8"), "a") as fh:  # JSON escapes for characters no page can carry
        fh.write('{"text": "nul \\u0000", "who": "\\udce9", "note": ["\\ud83d"]}\n')
    r = api.get("/api/board?slug=w&key=PROJ-8")
    assert r.status_code == 200, r.text
    assert [p["text"] for p in r.json()["posts"]] == ["first", "by hand", "second", "nul \ufffd"]
    assert r.json()["posts"][1] == hand_edited, "a hand-edited line comes back as it is"
    assert r.json()["posts"][3] == {"text": "nul \ufffd", "who": "\ufffd", "note": ["\ufffd"]}, "cleaned, all of it"
    assert r.json()["numbers"]["step_1_s"] == 300


# ---------- POST /api/board ----------


def test_a_person_posts_from_the_page(api: TestClient) -> None:
    board.post("w", "PROJ-8", "dev", "opened https://github.com/o/r/pull/12", step=3, kind="step")
    text = "merged as #12 <img src=x onerror=alert(1)>\nthe ticket said so"  # stored as sent
    r = api.post("/api/board", json={"slug": "w", "key": "PROJ-8", "text": text})
    assert (r.status_code, r.json()) == (200, {"ok": True, "post": last_line("w", "PROJ-8")})
    post = r.json()["post"]
    assert (post["who"], post["step"], post["kind"], post["text"]) == ("person", None, "person", text)
    assert [p["kind"] for p in api.get("/api/board?slug=w&key=PROJ-8").json()["posts"]] == ["step", "person"]


# A lone surrogate (JSON may spell one: a browser's JSON.stringify does) and a NUL: no reply, pipe or argument
# carries either, so each is kept as U+FFFD
ODD = b'{"slug": "w", "key": "PROJ-8", "text": "merged \\ud83d as #12\\u0000"}'


def test_a_post_no_page_or_prompt_could_carry_is_kept_cleaned(api: TestClient) -> None:
    r = api.post("/api/board", content=ODD)
    assert (r.status_code, r.json()["post"]["text"]) == (200, "merged \ufffd as #12\ufffd"), r.text
    assert last_line("w", "PROJ-8")["text"] == "merged \ufffd as #12\ufffd", "the file holds what the page was told"
    got = api.get("/api/board?slug=w&key=PROJ-8")
    assert (got.status_code, [p["text"] for p in got.json()["posts"]]) == (200, ["merged \ufffd as #12\ufffd"])


def test_an_agents_post_that_is_not_utf8_is_kept_cleaned(api: TestClient) -> None:
    """The real command, whose argument Python reads with each byte that is not UTF-8 as a lone surrogate."""
    argv: list[str | bytes] = [AI_FACT, "board", "post", "w", "PROJ-8", "1", b"caf\xe9 table"]
    r = subprocess.run(argv, capture_output=True, timeout=120, check=False)
    assert (r.returncode, r.stdout, r.stderr) == (0, b"posted to the board of w PROJ-8\n", b"")
    got = api.get("/api/board?slug=w&key=PROJ-8")
    assert got.status_code == 200, got.text
    assert [(p["who"], p["text"]) for p in got.json()["posts"]] == [("dev", "caf\ufffd table")]


def test_a_blank_or_too_long_post_is_a_400_and_nothing_is_written(api: TestClient) -> None:
    for body, error in [
        ({"text": ""}, "nothing to post"),
        ({"text": " \n\t"}, "nothing to post"),
        ({}, "nothing to post"),
        ({"text": None}, "nothing to post"),
        ({"text": ["merged"]}, "nothing to post"),  # not text
        ({"text": "x" * 4001}, "a post is at most 4000 characters"),
    ]:
        r = api.post("/api/board", json={"slug": "w", "key": "PROJ-8", **body})
        assert (r.status_code, r.json()) == (400, {"error": error}), body
    assert not paths.logs_dir().exists()
    assert api.post("/api/board", json={"slug": "w", "key": "PROJ-8", "text": "x" * 4000}).status_code == 200
    assert [p["text"] for p in board.read("w", "PROJ-8")] == ["x" * 4000], "the most a post holds, kept whole"


def test_a_post_to_a_factory_that_is_not_installed_is_a_400_and_nothing_is_written(api: TestClient) -> None:
    for body, error in [
        ({"key": "PROJ-8", "text": "merged"}, "item is not installed"),  # no slug: the page's name for none
        ({"slug": "nope", "key": "PROJ-8", "text": "merged"}, "nope is not installed"),
    ]:
        r = api.post("/api/board", json=body)
        assert (r.status_code, r.json()) == (400, {"error": error}), body
    assert not paths.logs_dir().exists()


@pytest.mark.parametrize("origin", [None, "http://evil.example", "null", "http://localhost:9999"])
def test_a_post_from_another_origin_is_a_403_and_nothing_is_written(origin: str | None) -> None:
    with page_client(origin=origin) as api:
        r = api.post("/api/board", json={"slug": "w", "key": "PROJ-8", "text": "approved the prod write"})
    assert (r.status_code, r.json()) == (403, {"error": "origin not allowed (same-origin only)"})
    assert not paths.logs_dir().exists()


def test_odd_names_are_cleaned_like_every_other_endpoint(api: TestClient, sandbox: Sandbox) -> None:
    for slug, key, text in [
        ("../W", "PROJ-8/..", "hi"),
        ("w", "PROJ-1 *) Bash(rm", "odd key"),
        ("w", None, "no ticket"),
    ]:
        assert api.post("/api/board", json={"slug": slug, "key": key, "text": text}).status_code == 200
    written = sorted(p.relative_to(sandbox.data).as_posix() for p in sandbox.data.rglob("*"))
    boards = ["logs/w.board.jsonl", "logs/w__PROJ-1Bashrm.board.jsonl", "logs/w__PROJ-8.board.jsonl"]
    assert written == ["logs", *boards, "runs", "runs/w.json"]
    got = api.get("/api/board", params={"slug": "../W", "key": "PROJ-8/.."}).json()
    assert (got["slug"], got["key"], [p["text"] for p in got["posts"]]) == ("w", "PROJ-8", ["hi"])
