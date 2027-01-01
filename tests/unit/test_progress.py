"""progress.py: `ai-fact progress`, the line an agent writes to say which step it is on."""

import json
from typing import Any

import pytest

from ai_fact import progress
from tests.conftest import Sandbox


def rows(sandbox: Sandbox) -> list[dict[str, Any]]:
    return [json.loads(ln) for ln in (sandbox.data / "runs" / "progress.jsonl").read_text().splitlines()]


def test_progress_appends_one_line_per_report(sandbox: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    progress.main(["w", "PROJ-1", "2"])
    progress.main(["w", "PROJ-1", "3", "rev", "done"])
    got = rows(sandbox)
    assert [(r["step"], r["who"], r["status"]) for r in got] == [(2, "", "running"), (3, "rev", "done")]
    assert [json.loads(ln) for ln in capsys.readouterr().out.splitlines()] == got


def test_progress_needs_slug_key_and_step(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as e:
        progress.main(["w", "PROJ-1"])
    assert e.value.code == 2
    assert capsys.readouterr().err == "usage: ai-fact progress <slug> <key> <step> [who] [status]\n"


@pytest.mark.parametrize(("step", "kept"), [("-1", -1), ("07", 7), ("review", "review"), ("2.5", "2.5")])
def test_a_step_is_a_number_when_it_is_one(sandbox: Sandbox, step: str, kept: int | str) -> None:
    progress.main(["w", "PROJ-1", step])
    assert rows(sandbox)[0]["step"] == kept


def test_each_line_names_its_run_and_when(sandbox: Sandbox) -> None:
    progress.main(["w", "PROJ-1", "1", "dev"])
    [r] = rows(sandbox)
    assert r.pop("at")[:2] == "20"
    assert r == {"slug": "w", "key": "PROJ-1", "step": 1, "who": "dev", "status": "running"}


def test_a_report_adds_to_the_lines_already_there(sandbox: Sandbox) -> None:
    f = sandbox.data / "runs" / "progress.jsonl"
    f.parent.mkdir(parents=True)
    f.write_text('{"slug": "old"}\n')
    progress.main(["w", "PROJ-1", "1"])
    assert [r["slug"] for r in rows(sandbox)] == ["old", "w"]
