"""playbooks.claude answered in-process, so a test controls each answer a job gets.

By default it answers as the old self-check's fake did: every pushback is one recurring group, the first
question a one-off; four test cases; the judge fails case 1 the first time, so a draft gets one patch.
"""

import json
from collections.abc import Callable
from typing import Any

from ai_fact import paths
from ai_fact import playbooks as pb

Moment = dict[str, Any]
SKILL_MD = "```\n---\nname: whatever\ndescription: Use when shipping a fix\n---\n## Steps\n1. Airflow\n```"
PLAN = "1. trigger the Airflow DAG"


def moments() -> list[Moment]:
    """What discovery saved: playbooks/moments.json."""
    found: list[Moment] = json.loads((paths.playbooks_dir() / "moments.json").read_text())
    return found


def ids(ms: list[Moment], kind: str) -> list[str]:
    return [m["id"] for m in ms if m["kind"] == kind]


def stuck(i: str, at: str, session: str = "") -> Moment:
    """An open pushback as discovery saves it, at `at`. Each has its own agent reply, so none merge."""
    return {
        "id": i,
        "at": at,
        "session": session or f"s-{i}",
        "kind": "corrected",
        "task": "ship the fix",
        "agent": f"Done, reply {i}.",
        "person": "no, use the DAG",
        "after": "",
        "status": "open",
    }


def recurring_cron(ms: list[Moment]) -> list[dict[str, Any]]:
    """The old fake's groups: the pushbacks share one cause; one question alone is not drafted yet."""
    return [
        {"name": "Use Airflow not cron", "kind": "playbook", "stuck": "uses cron", "ids": ids(ms, "corrected")},
        {"name": "One off", "kind": "playbook", "stuck": "seen once", "ids": ids(ms, "asked")[:1]},
    ]


class JobClaude:
    """Records the schema and the prompt of every call; `fail_on` makes the call whose prompt holds it raise."""

    def __init__(self, groups: Callable[[list[Moment]], list[dict[str, Any]]] = recurring_cron) -> None:
        self.groups = groups
        self.calls: list[Any] = []
        self.prompts: list[str] = []
        self.fail_on = ""

    def __call__(
        self,
        prompt: str,
        system: str | None = None,
        schema: dict[str, Any] | None = None,
        playbook: str | None = None,
        tag: str | None = None,
    ) -> Any:
        self.calls.append(schema)
        self.prompts.append(prompt)
        if schema is pb.GROUPS:
            return {"groups": self.groups(moments())}
        if self.fail_on and self.fail_on in prompt:
            raise RuntimeError("claude stopped")
        if schema is pb.CASES:
            return {"cases": [{"request": f"ship it {i}", "must": "trigger the Airflow DAG"} for i in range(4)]}
        if schema is pb.VERDICTS:
            n = prompt.count("\nCase ")
            first = sum(1 for x in self.calls if x is pb.VERDICTS) == 1
            return {"results": [{"pass": not (first and i == 0), "why": "ok"} for i in range(n + 1)][:n]}
        if playbook:
            return PLAN
        return SKILL_MD
