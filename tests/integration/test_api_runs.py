"""POST /api/run and what runs leave behind: GET /api/log, /api/runs and /api/progress.

A run is a detached `ai-fact run` process and the server keeps no run state, so a restarted server
still follows a run an earlier one started, and still refuses to start it twice."""

import contextlib
import datetime
import json
import os
import subprocess
import sys
import time
import types
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ai_fact import paths, runner
from ai_fact.services import runs
from tests.conftest import Sandbox, script
from tests.integration.api_client import free_port, page_client
from tests.integration.helpers import AI_FACT

LIVE = f"pid={os.getpid()} ==="  # a run header whose runner is alive: this test's own pid


@pytest.fixture
def api() -> Iterator[TestClient]:
    with page_client() as client:
        yield client


@dataclass
class FakeRun:
    argv: list[str]
    kwargs: dict[str, Any]
    pid: int = 4242
    returncode: int | None = 0  # over already: the server's wait for its first log line ends at once

    def wait(self) -> int:
        return 0


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[FakeRun]:
    """The runs the server starts, recorded instead of spawned."""
    out: list[FakeRun] = []

    def popen(argv: list[str], **kwargs: Any) -> FakeRun:
        out.append(FakeRun(argv, kwargs))
        return out[-1]

    monkeypatch.setattr(runs, "subprocess", types.SimpleNamespace(Popen=popen, STDOUT=subprocess.STDOUT))
    return out


def logs(sandbox: Sandbox) -> Path:
    d = sandbox.data / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def follow(get: Callable[[str], Any], slug: str, key: str = "") -> dict[str, Any]:
    """Poll the log as the page does until the run is over."""
    log: dict[str, Any] = {}
    for _ in range(600):
        log = get(f"/api/log?slug={slug}&key={key}")
        if log["running"] is False:
            return log
        time.sleep(0.1)
    raise AssertionError(f"the run never ended: {log}")


def call(port: int, path: str, body: dict[str, Any] | None = None) -> Any:
    """What the page's fetch sends a real server: its Origin, and JSON on a POST."""
    data = None if body is None else json.dumps(body).encode()
    headers = {"Origin": f"http://localhost:{port}", "Content-Type": "application/json"}
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data, headers)
    with urllib.request.urlopen(request, timeout=10) as res:
        return json.loads(res.read())


def serve(port: int, env: dict[str, str]) -> subprocess.Popen[str]:
    p = subprocess.Popen(
        [AI_FACT, "serve", "--port", str(port)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env
    )
    for _ in range(100):
        with contextlib.suppress(OSError):
            if call(port, "/api/ping") == {"ok": True}:
                return p
        time.sleep(0.1)
    p.kill()
    raise AssertionError(f"the server never answered: {p.communicate()[0]}")


def stop(p: subprocess.Popen[str]) -> str:
    """Stop the server as a restart would, and return what it printed."""
    p.terminate()
    return p.communicate(timeout=10)[0]


# ---------- POST /api/run ----------


def test_run_now_starts_a_workflow_and_the_page_follows_it_to_its_end(api: TestClient, sandbox: Sandbox) -> None:
    sandbox.spec("fix-bugs", {"kind": "workflow", "steps": [{"who": "a1", "name": "dev", "do": "fix the bug"}]})
    started = api.post("/api/run", json={"slug": "fix-bugs", "key": "PROJ-5"}).json()
    assert started == {"ok": True, "started": "fix-bugs", "key": "PROJ-5"}

    log = follow(lambda path: api.get(path).json(), "fix-bugs", "PROJ-5")
    assert log["log"].startswith("=== run fix-bugs PROJ-5 "), log
    assert log["log"].endswith("=== end: done ===\n"), log
    [done] = api.get("/api/runs").json()
    assert (done["slug"], done["key"], done["status"]) == ("fix-bugs", "PROJ-5", "done")
    steps = [json.loads(ln) for ln in paths.progress_file().read_text().splitlines()]
    assert api.get("/api/progress").json()["fix-bugs::PROJ-5"] == [s for s in steps if s.get("key") == "PROJ-5"][-1]


def test_a_run_outlives_the_server_that_started_it(sandbox: Sandbox, tmp_path: Path) -> None:
    skill = sandbox.home / ".claude" / "skills" / "watch" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: watch\n---\nLook around.\n")
    sandbox.spec(
        "watch", {"kind": "playbook", "skillPath": "~/.claude/skills/watch/SKILL.md", "prompt": "Look at KEY."}
    )
    gate = tmp_path / "gate"  # the run's claude waits for it, so the run is still going across the restart
    held = script(
        tmp_path / "held-claude", f'while [ ! -e "{gate}" ]; do sleep 0.1; done\nexec "{sandbox.claude}" "$@"'
    )
    env = sandbox.env(AI_FACT_CLAUDE=str(held))
    port = free_port()

    first = serve(port, env)
    try:
        assert call(port, "/api/run", {"slug": "watch", "key": "PROJ-3"}) == {
            "ok": True,
            "started": "watch",
            "key": "PROJ-3",
        }
    finally:
        printed = stop(first)
    assert printed == f"ai-fact on http://localhost:{port}  (ctrl-C to stop)\n"  # quiet: no request is logged
    assert runner.latest_run("watch", "PROJ-3")[1] is True, "the run ended with the server that started it"

    second = serve(port, env)
    try:
        assert call(port, "/api/log?slug=watch&key=PROJ-3")["running"] is True
        refused = {"ok": False, "error": "PROJ-3 is already running in watch"}
        assert call(port, "/api/run", {"slug": "watch", "key": "PROJ-3"}) == refused
        gate.touch()
        log = follow(lambda path: call(port, path), "watch", "PROJ-3")
        assert log["log"].endswith("=== end: done ===\n"), log
        assert [(r["key"], r["status"]) for r in call(port, "/api/runs")] == [("PROJ-3", "done")]
    finally:
        gate.touch()
        stop(second)


def test_a_slug_that_is_not_installed_is_refused(api: TestClient, started: list[FakeRun]) -> None:
    r = api.post("/api/run", json={"slug": "nope"}).json()
    assert r == {"ok": False, "error": "nope is not installed yet — click Install first."}
    assert started == []


def test_a_ticket_that_is_running_is_not_started_again(
    api: TestClient, sandbox: Sandbox, started: list[FakeRun]
) -> None:
    sandbox.spec("w", {})
    ticket_log = logs(sandbox) / "w__PROJ-1.log"
    ticket_log.write_text(f"=== run w PROJ-1 2099 {LIVE}\nmine\n")  # a live runner and no end line
    assert api.post("/api/run", json={"slug": "w", "key": "PROJ-1"}).json() == {
        "ok": False,
        "error": "PROJ-1 is already running in w",
    }
    assert started == [], "a running ticket was started again"
    assert api.post("/api/run", json={"slug": "w", "key": "PROJ-2"}).json() == {
        "ok": True,
        "started": "w",
        "key": "PROJ-2",
    }
    ticket_log.write_text(f"=== run w PROJ-1 2099 {LIVE}\nmine\n=== end: done ===\n")
    assert api.post("/api/run", json={"slug": "w", "key": "PROJ-1"}).json()["ok"] is True
    assert [r.argv[-1] for r in started] == ["PROJ-2", "PROJ-1"]


def test_discovery_and_pruning_never_run_at_once(api: TestClient, sandbox: Sandbox, started: list[FakeRun]) -> None:
    sandbox.spec("playbook-pruner", {"kind": "pipeline", "job": "prune"})
    miner = logs(sandbox) / "playbook-miner.log"
    miner.write_text(f"=== run playbook-miner - 2099 {LIVE}\nscan\n")
    refused = {"ok": False, "error": "discovery or pruning is already running: its log is in the corner"}
    assert api.post("/api/run", json={"slug": "playbook-pruner"}).json() == refused
    assert started == []
    miner.write_text(f"=== run playbook-miner - 2099 {LIVE}\nscan\n=== end: done ===\n")
    assert api.post("/api/run", json={"slug": "playbook-pruner"}).json() == {
        "ok": True,
        "started": "playbook-pruner",
        "key": "",
    }


def test_a_run_starts_in_the_data_dir_and_logs_to_its_tickets_log(
    api: TestClient, sandbox: Sandbox, started: list[FakeRun]
) -> None:
    sandbox.spec("fix-bugs", {})
    body = {"slug": "Fix-Bugs", "key": "PROJ-5; rm -rf ~", "context": "  only the urgent ones \n"}
    assert api.post("/api/run", json=body).json() == {"ok": True, "started": "fix-bugs", "key": "PROJ-5rm-rf"}
    [run] = started
    # no flag rides in on the key
    assert run.argv == [sys.executable, "-m", "ai_fact", "run", "fix-bugs", "PROJ-5rm-rf"]
    assert run.kwargs["cwd"] == paths.data_dir()
    assert run.kwargs["stdout"].name == str(paths.log_file("fix-bugs", "PROJ-5rm-rf"))
    assert run.kwargs["stderr"] == subprocess.STDOUT
    assert run.kwargs["env"] == {**os.environ, paths.CONTEXT_ENV: "only the urgent ones"}


@pytest.mark.parametrize("key", ["-", "--", "*-*"])
def test_a_key_with_no_letter_or_digit_starts_the_no_ticket_task(
    api: TestClient, sandbox: Sandbox, started: list[FakeRun], key: str
) -> None:
    """As the board and the orchestrator read it: '-' in `ai-fact board post` is the no-ticket board."""
    sandbox.spec("w", {})
    assert api.post("/api/run", json={"slug": "w", "key": key}).json() == {"ok": True, "started": "w", "key": ""}
    assert [r.argv[-1] for r in started] == ["w"], "no key on the runner's argv"
    assert api.get("/api/board", params={"slug": "w", "key": key}).json()["key"] == ""


def test_the_run_it_on_text_is_cut_at_2000_characters_and_left_out_when_blank(
    api: TestClient, sandbox: Sandbox, started: list[FakeRun]
) -> None:
    sandbox.spec("w", {})
    for context in ("x" * 5000, "   ", None):
        api.post("/api/run", json={"slug": "w", "context": context})
    assert started[0].kwargs["env"][paths.CONTEXT_ENV] == "x" * 2000
    assert [r.kwargs["env"] for r in started[1:]] == [None, None]  # the server's own environment


# ---------- GET /api/log ----------


def test_the_log_is_the_newest_run_and_whether_it_is_going(api: TestClient, sandbox: Sandbox) -> None:
    newest = f"=== run w - 2099 {LIVE}\nworking\n"
    (logs(sandbox) / "w.log").write_text("=== run w - 2098 pid=1 ===\nold\n=== end: failed ===\n" + newest)
    assert api.get("/api/log?slug=w").json() == {"slug": "w", "log": newest, "running": True}
    (logs(sandbox) / "w.log").write_text("=== run w - 2099 ===\nfrom before pids were logged\n")
    assert api.get("/api/log?slug=w").json()["running"] is None


def test_before_anything_is_logged_the_page_says_so(api: TestClient) -> None:
    assert api.get("/api/log?slug=w").json() == {"slug": "w", "log": "(no output yet)", "running": None}


def test_with_no_log_the_page_gets_the_newest_report(api: TestClient, sandbox: Sandbox) -> None:
    (logs(sandbox) / "w-20990101-0900.md").write_text("old report")
    (logs(sandbox) / "w-20990102-0900.md").write_text("new report")
    assert api.get("/api/log?slug=w").json() == {"slug": "w", "log": "new report", "running": None}
    assert api.get("/api/log?slug=w&key=PROJ-1").json()["log"] == "(no output yet)"  # never for a ticket


def test_a_huge_log_keeps_its_first_line_and_the_last_200000_characters(api: TestClient, sandbox: Sandbox) -> None:
    head = f"=== run w - 2099 {LIVE}"
    text = f"{head}\n" + "x" * 250000 + "the end"
    (logs(sandbox) / "w.log").write_text(text)
    cut = len(text) - 200000
    assert api.get("/api/log?slug=w").json()["log"] == f"{head}\n… ({cut} earlier characters cut) …\n{text[-200000:]}"


def test_the_slug_and_key_cannot_reach_another_file(api: TestClient, sandbox: Sandbox) -> None:
    (logs(sandbox) / "x-1.md").write_text("another playbook's report")
    (sandbox.data / "secret.log").write_text("=== run secret - 2099 ===\nprivate\n")
    for query in ("slug=../secret", "slug=w&key=../../secret", "slug=*", "slug=w&key=/../secret"):
        log = api.get(f"/api/log?{query}").json()
        assert log["log"] == "(no output yet)", query
    assert api.get("/api/log?slug=../Secret").json()["slug"] == "secret"


def test_the_log_answers_on_every_path_that_starts_with_api_log(api: TestClient, sandbox: Sandbox) -> None:
    (logs(sandbox) / "w.log").write_text("=== run w - 2099 pid=1 ===\ndone\n=== end: done ===\n")
    want = api.get("/api/log?slug=w").json()
    assert want["log"].endswith("done\n=== end: done ===\n")
    for path in ("/api/logs?slug=w", "/api/log/tail?slug=w"):  # the old server matched these with startswith
        assert api.get(path).json() == want, path


def test_query_strings_parse_as_before(api: TestClient, sandbox: Sandbox) -> None:
    (logs(sandbox) / "w.log").write_text("=== run w - 2099 pid=1 ===\nw's\n=== end: done ===\n")
    # the first of a repeated name wins, and a blank value counts as missing (the page sends key= blank)
    assert api.get("/api/log?slug=w&slug=other&key=").json()["log"].endswith("w's\n=== end: done ===\n")


# ---------- GET /api/runs and /api/progress ----------


def test_runs_is_the_last_200_lines_skipping_any_that_are_not_json(api: TestClient, sandbox: Sandbox) -> None:
    assert api.get("/api/runs").json() == []
    lines = [
        json.dumps({"slug": "w", "key": f"PROJ-{i}", "status": "done", "at": "2099", "cost": i}) for i in range(250)
    ]
    sandbox.data.mkdir()
    paths.runs_log().write_text("\n".join([*lines[:100], "half a line", *lines[100:]]) + "\n")
    assert api.get("/api/runs").json() == [json.loads(ln) for ln in lines[51:]]  # 200 lines, one of them bad


def write_runs(sandbox: Sandbox, *rows: Any) -> None:
    """runs.jsonl with one line per row: a str as it is, anything else as JSON."""
    sandbox.data.mkdir()
    paths.runs_log().write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows))


def test_since_adds_every_line_timed_at_or_after_it_however_many_came_after(api: TestClient, sandbox: Sandbox) -> None:
    """The page asks since its oldest open task started: a moved line 200 others followed is still there, with the
    last 200 as before (a line with no time in it too), in file order, each line once."""

    def line(status: str, hm: str, **more: Any) -> dict[str, Any]:
        return {"slug": "fix", "key": "PROJ-8", "status": status, "at": f"2026-12-31T{hm}:00+00:00", **more}

    early, moved = line("done", "10:04"), line("moved", "10:05", to="review", toId="wf-rev")
    back = line("done", "11:00")
    odd = ["half a line", 42, {"slug": "fix", "at": 1767204000}, {"slug": "fix", "status": "done"}]  # no time in them
    others = [{"slug": f"watch{i % 5}", "key": "", "status": "done", "at": "x"} for i in range(199)]
    write_runs(sandbox, early, *odd, moved, *others, back)
    since = int(datetime.datetime.fromisoformat(moved["at"]).timestamp() * 1000)  # the moved line's own time
    assert api.get("/api/runs").json() == [*others, back]
    assert api.get(f"/api/runs?since={since}").json() == [moved, *others, back]
    assert api.get(f"/api/runs?since={since + 1}").json() == [*others, back]
    assert api.get(f"/api/runs?since={since - 60000}").json() == [early, moved, *others, back]
    r = api.get("/api/runs?since=soon")
    assert (r.status_code, r.json()) == (500, {"error": "could not convert string to float: 'soon'"})


def test_since_adds_at_most_the_5000_newest_lines_timed_since_then(api: TestClient, sandbox: Sandbox) -> None:
    at = "2026-12-31T10:00:00+00:00"
    timed = [{"slug": "w", "key": f"PROJ-{i}", "status": "done", "at": at} for i in range(5001)]
    untimed = [{"slug": "w", "key": "", "status": "done", "at": "x"} for _ in range(200)]
    write_runs(sandbox, *timed, *untimed)
    assert api.get("/api/runs?since=0").json() == [*timed[1:], *untimed]


def test_progress_is_the_latest_step_of_each_ticket(api: TestClient, sandbox: Sandbox) -> None:
    assert api.get("/api/progress").json() == {}
    steps = [
        {"slug": "w", "key": "PROJ-1", "step": 1, "who": "dev", "status": "working", "at": "1"},
        {"slug": "w", "key": "PROJ-1", "step": 2, "who": "rev", "status": "working", "at": "2", "note": "kept"},
        {"slug": "w", "step": "meeting", "at": "3"},
        {"key": "PROJ-9", "step": 1},  # no slug: skipped
    ]
    paths.progress_file().parent.mkdir(parents=True)
    paths.progress_file().write_text("\n".join([*map(json.dumps, steps), "half a line"]) + "\n")
    assert api.get("/api/progress").json() == {"w::PROJ-1": steps[1], "w::": steps[2]}


def test_runs_returns_whatever_an_agent_appended_as_written(api: TestClient, sandbox: Sandbox) -> None:
    # a workflow's skill tells the agent to append its own line: any JSON, any field types
    lines = [{"ticket": "PROJ-5", "workflow": "fix", "status": "done", "pr": 123, "at": 1767204000}, 42, "done", None]
    sandbox.data.mkdir()
    paths.runs_log().write_text("".join(json.dumps(ln) + "\n" for ln in lines))
    assert (api.get("/api/runs").status_code, api.get("/api/runs").json()) == (200, lines)


def test_progress_returns_any_step_as_written(api: TestClient, sandbox: Sandbox) -> None:
    steps = [{"slug": "w", "key": "PROJ-1", "step": 2.5, "who": ["dev"]}, {"slug": 5, "key": None, "step": {"n": 1}}]
    paths.progress_file().parent.mkdir(parents=True)
    paths.progress_file().write_text("".join(json.dumps(s) + "\n" for s in steps))
    r = api.get("/api/progress")
    assert (r.status_code, r.json()) == (200, {"w::PROJ-1": steps[0], "5::None": steps[1]})
