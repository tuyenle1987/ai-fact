"""taskstats.py: a task's numbers, measured from the times the code wrote down (progress.jsonl and the board)."""

import contextlib
import json
import sqlite3
from typing import Any

from ai_fact import paths, taskstats
from ai_fact import progress as agent_report


def at(day: int, hhmm: str) -> str:
    """A fixed time on 2026-12-<day>: the test's own, never the clock's."""
    return f"2026-12-{day:02d}T{hhmm}:00Z"


def progress(*lines: tuple[str, int, str, str], slug: str = "w", key: str = "PROJ-8", **extra: Any) -> None:
    """Progress lines (at, step, who, status) as the orchestrator writes them, each with `extra`."""
    f = paths.progress_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a") as fh:
        for when, step, who, status in lines:
            line = {"slug": slug, "key": key, "step": step, "who": who, "status": status, "at": when}
            fh.write(json.dumps(line | {"from": "orchestrator"} | extra) + "\n")


def posted(when: str, text: str, key: str = "PROJ-8") -> None:
    """A post on the board of w <key> at a fixed time."""
    f = paths.board_file("w", key)
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a") as fh:
        fh.write(json.dumps({"at": when, "who": "dev", "step": 1, "kind": "post", "text": text}) + "\n")


def test_total_time_runs_from_the_lifes_first_line_to_its_last() -> None:
    assert taskstats.measure("w", "PROJ-8") == {}, "no progress file yet"
    progress((at(1, "10:00"), 1, "dev", "running"), (at(1, "12:05"), 2, "rev", "running"))
    assert taskstats.measure("w", "PROJ-8") == {
        "total_s": 7500,
        "waiting_s": 0,
        "review_rounds": 0,
        "step_1_s": 7500,
        "step_2_s": 0,
    }
    so_far = taskstats.measure("w", "PROJ-8", until=at(1, "12:35"))  # now, for a task still going: the gap closes
    assert (so_far["total_s"], so_far["step_2_s"]) == (9300, 1800)
    assert taskstats.measure("w", "PROJ-9") == {}, "a task with no lines"


def test_waiting_on_a_person_adds_every_gap_after_a_needs_you_line() -> None:  # Review Focus 5
    progress(
        (at(1, "09:00"), 1, "dev", "running"),
        (at(1, "10:00"), 2, "human", "needs-you"),  # the human step
        (at(1, "10:00"), 2, "done", "needs-you"),  # the run's end line
        (at(3, "10:00"), 3, "rev", "running"),  # the re-run, two days later
    )
    assert taskstats.measure("w", "PROJ-8")["waiting_s"] == 172800
    progress(
        (at(3, "10:30"), 3, "rev", "needs-you"),  # a gate
        (at(3, "10:30"), 3, "done", "needs-you"),
        (at(3, "11:00"), 1, "dev", "running"),
        (at(3, "11:10"), 3, "done", "done"),
    )
    assert taskstats.measure("w", "PROJ-8")["waiting_s"] == 172800 + 1800


def test_time_per_step_adds_every_round_of_a_loop() -> None:
    progress(
        (at(1, "10:00"), 4, "dev", "running"),
        (at(1, "10:10"), 5, "rev", "running"),
        (at(1, "10:15"), 4, "dev", "running"),  # loop round 2
        (at(1, "10:35"), 5, "rev", "running"),
        (at(1, "10:35"), 5, "rev", "waiting"),  # rev is busy on another task: no step time
        (at(1, "10:50"), 5, "rev", "running"),
        (at(1, "10:55"), 6, "dev", "meeting"),  # the meeting: no step time
        (at(1, "11:30"), 5, "done", "done"),
    )
    want = {"total_s": 5400, "waiting_s": 0, "review_rounds": 2, "step_4_s": 1800, "step_5_s": 600}
    assert taskstats.measure("w", "PROJ-8", rounds=2) == want
    assert taskstats.measure("w", "PROJ-8", rounds=2, until=at(2, "09:00")) == want, "a finished task stays as it was"


def test_time_to_pr_is_the_first_pr_link_on_the_board_and_missing_without_one() -> None:
    assert taskstats.PR_LINK.pattern == r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+"
    progress((at(1, "10:00"), 1, "dev", "running"), (at(1, "11:30"), 2, "rev", "running"))
    progress((at(1, "10:00"), 1, "dev", "running"), key="PROJ-9")
    posted(at(1, "10:30"), "see https://github.com/o/r/issues/3")
    posted("not a time", "https://github.com/o/r/pull/1")  # a hand-edited line
    posted(at(1, "11:10"), "opened https://github.com/o/r/pull/12 for review")
    posted(at(1, "11:20"), "and https://github.com/o/r/pull/13")
    posted(at(1, "10:20"), "only https://github.com/o/r/issues/3", key="PROJ-9")
    assert taskstats.measure("w", "PROJ-8")["time_to_pr_s"] == 4200
    assert "time_to_pr_s" not in taskstats.measure("w", "PROJ-9")


def test_a_pr_link_a_move_brought_is_not_this_factorys_pr() -> None:
    progress((at(1, "10:00"), 1, "rev", "running"), (at(1, "10:30"), 2, "rev2", "running"))
    f = paths.board_file("w", "PROJ-8")
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "a") as fh:  # as a move writes them, in the same second as this run's first line
        note = "Moved here from Fix: https://github.com/o/r/pull/12 needs a review. What it posted follows."
        fh.write(json.dumps({"at": at(1, "10:00"), "who": "Fix", "kind": "handoff", "text": note}) + "\n")
        copy = {"at": at(1, "10:00"), "who": "dev", "kind": "step", "from": "Fix"}
        fh.write(json.dumps(copy | {"text": "opened https://github.com/o/r/pull/12"}) + "\n")
    assert "time_to_pr_s" not in taskstats.measure("w", "PROJ-8")
    posted(at(1, "10:20"), "pushed a fix to https://github.com/o/r/pull/12")
    assert taskstats.measure("w", "PROJ-8")["time_to_pr_s"] == 1200, "its own post of the link counts"


def test_a_new_task_on_the_same_ticket_starts_fresh() -> None:  # Review Focus 5
    progress((at(1, "10:00"), 1, "dev", "running"), (at(1, "11:00"), 2, "done", "done"))
    posted(at(1, "10:30"), "https://github.com/o/r/pull/12")
    progress((at(1, "11:00"), 1, "dev", "running"), slug="other")  # another factory, same ticket
    with open(paths.progress_file(), "a") as fh:
        fh.write('[1]\n{"slug": "w", "key": "PROJ-8", "at": "never", "who": "dev"}\n{"slug": "w", "ke\n')
    progress((at(2, "09:00"), 1, "dev", "running"), (at(2, "09:20"), 2, "rev", "running"))
    assert [r["at"] for r in taskstats.life("w", "PROJ-8")] == [at(2, "09:00"), at(2, "09:20")]
    numbers = taskstats.measure("w", "PROJ-8")
    assert numbers["total_s"] == 1200
    assert "time_to_pr_s" not in numbers, "the PR link was the finished task's"


def test_a_task_that_moved_on_finished_here_so_the_tickets_next_task_starts_fresh() -> None:
    progress((at(1, "10:00"), 1, "dev", "running"), (at(1, "11:00"), 2, "done", "moved"))
    posted(at(1, "10:30"), "https://github.com/o/r/pull/12")
    assert taskstats.measure("w", "PROJ-8", until=at(2, "09:00"))["total_s"] == 3600, "it ends at its moved line"
    progress((at(2, "09:00"), 1, "dev", "running"))  # the ticket came back
    assert [r["at"] for r in taskstats.life("w", "PROJ-8")] == [at(2, "09:00")]
    assert taskstats.posts("w", "PROJ-8") == [], "the moved task's posts are not this one's"


def test_a_line_an_agent_writes_is_no_number() -> None:  # spec anti-goal: a number an agent guessed
    progress((at(1, "10:00"), 1, "dev", "running"))
    agent_report.main(["w", "PROJ-8", "1", "done", "done"])  # `ai-fact progress`, which an agent may run mid-step
    agent_report.main(["w", "PROJ-8", "1", "dev", "needs-you"])
    progress((at(1, "10:30"), 2, "rev", "running"), (at(1, "11:00"), 2, "done", "done"))
    assert [r["who"] for r in taskstats.life("w", "PROJ-8")] == ["dev", "rev", "done"], (
        "it neither ends nor splits a life"
    )
    assert taskstats.measure("w", "PROJ-8") == {
        "total_s": 3600,
        "waiting_s": 0,
        "review_rounds": 0,
        "step_1_s": 1800,
        "step_2_s": 1800,
    }


def test_review_rounds_add_up_over_every_run_of_the_task() -> None:
    progress((at(1, "10:00"), 1, "dev", "running"), (at(1, "10:10"), 2, "rev", "running"), rounds=0)
    progress((at(1, "10:20"), 1, "dev", "running"), (at(1, "10:30"), 2, "rev", "running"), rounds=1)  # round 2
    progress((at(1, "10:40"), 2, "rev", "needs-you"), (at(1, "10:40"), 2, "done", "needs-you"), rounds=1)  # a gate
    assert taskstats.measure("w", "PROJ-8")["review_rounds"] == 1, "what the orchestrator wrote down, for the page"
    # the re-run starts from the top and its loop counts from 0 again: the task's count goes on
    progress((at(1, "11:00"), 1, "dev", "running"), (at(1, "11:10"), 2, "rev", "running"), rounds=0)
    assert taskstats.measure("w", "PROJ-8")["review_rounds"] == 1
    assert taskstats.measure("w", "PROJ-8", rounds=1)["review_rounds"] == 2, "the round the orchestrator just counted"
    progress((at(1, "11:20"), 2, "human", "needs-you"), (at(1, "11:20"), 3, "done", "needs-you"), rounds=1)
    progress((at(1, "12:00"), 3, "done", "done"), rounds=1)  # resumed past the human step: its count carried on
    assert taskstats.measure("w", "PROJ-8")["review_rounds"] == 2
    assert taskstats.measure("w", "PROJ-8", rounds=1)["review_rounds"] == 2


def test_a_tasks_posts_are_the_ones_after_the_tickets_last_task_finished() -> None:
    posted(at(1, "09:00"), "before anything")
    progress((at(1, "10:00"), 1, "dev", "running"), (at(1, "11:00"), 2, "done", "done"))
    posted(at(1, "11:00"), "the first task's outcome")
    assert [p["text"] for p in taskstats.posts("w", "PROJ-8")] == ["before anything", "the first task's outcome"]
    posted(at(1, "12:00"), "for the next one: check the index")
    progress((at(2, "10:00"), 1, "dev", "running"))  # the ticket's next task
    posted(at(2, "10:05"), "found it")
    posted("not a time", "by hand")  # a hand-edited line: no task can be told for it, so it stays
    assert [p["text"] for p in taskstats.posts("w", "PROJ-8")] == [
        "for the next one: check the index",
        "found it",
        "by hand",
    ]
    assert [p["text"] for p in taskstats.posts("w", "PROJ-9")] == [], "another ticket's board"


def test_a_task_that_just_finished_is_measured_up_to_its_done_line() -> None:
    progress((at(1, "10:00"), 1, "dev", "running"), (at(1, "10:40"), 2, "done", "done"))
    posted(at(1, "11:00"), "merged https://github.com/o/r/pull/12")  # after it finished: not in its life
    life = taskstats.life("w", "PROJ-8")
    assert (life[0]["at"], life[-1]["who"]) == (at(1, "10:00"), "done"), "measured right after its done line"
    assert taskstats.measure("w", "PROJ-8") == {"total_s": 2400, "waiting_s": 0, "review_rounds": 0, "step_1_s": 2400}


def test_save_keeps_one_set_per_life_and_typical_is_the_median_of_the_last_20() -> None:
    for i in range(1, 26):
        assert taskstats.save("w", f"PROJ-{i}", {"total_s": i, "review_rounds": 1}, started=at(1, f"10:{i:02d}"))
    assert taskstats.typical("w") == {"total_s": 15.5, "review_rounds": 1}
    assert not taskstats.save("w", "PROJ-25", {"total_s": 999}, started=at(1, "10:25")), "the same life again"
    assert taskstats.save("w", "PROJ-25", {"total_s": 26}, started=at(2, "10:00")), "the ticket's next task"
    assert taskstats.save("other", "PROJ-25", {"total_s": 1000}, started=at(2, "10:00")), "another factory's"
    assert taskstats.typical("w") == {"total_s": 16.5, "review_rounds": 1}
    assert taskstats.typical("w", n=2) == {"total_s": 25.5, "review_rounds": 1}
    assert taskstats.typical("nobody") == {}
    with contextlib.closing(sqlite3.connect(paths.db_file())) as c:
        rows = c.execute(
            "SELECT slug, key, started, name, value FROM task_stats WHERE slug = 'w' AND key = 'PROJ-25'"
        ).fetchall()
    assert sorted(rows) == [
        ("w", "PROJ-25", at(1, "10:25"), "review_rounds", 1.0),
        ("w", "PROJ-25", at(1, "10:25"), "total_s", 25.0),
        ("w", "PROJ-25", at(2, "10:00"), "total_s", 26.0),
    ]


def test_describe_reads_plainly() -> None:
    numbers = {"total_s": 7500, "time_to_pr_s": 4200, "waiting_s": 30, "review_rounds": 2, "step_3_s": 600}
    assert taskstats.describe(numbers, {"total_s": 3600}).splitlines() == [
        "- total time: 2h 05m (typical 1h 00m)",
        "- time to PR: 1h 10m",
        "- waiting on a person: 30s",
        "- review rounds: 2",
        "- step 3: 10m",
    ]
    assert taskstats.describe({"review_rounds": 1, "step_10_s": 60, "step_9_s": 59}, {"review_rounds": 1.5}) == (
        "- review rounds: 1 (typical 1.5)\n- step 9: 59s\n- step 10: 1m"
    )
    assert taskstats.describe({}) == "(not measured)"
