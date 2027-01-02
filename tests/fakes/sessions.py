"""Claude Code session logs as discovery reads them: ~/.claude/projects/<project>/<session>.jsonl.

The same lines the old self-check wrote: a person correcting the agent, a question it asked, a skill it
used, and turns nobody typed.
"""

import json
from typing import Any

ORDER = [1, 2, 3, 9, 4, 5, 6, 7, 8]  # the order lines are written in, so timestamps only go up


def text(t: str) -> list[dict[str, str]]:
    """An assistant reply's content."""
    return [{"type": "text", "text": t}]


def entry(kind: str, content: Any, n: int, session: str, *, day: str = "2099-01-01", **kw: Any) -> str:
    """One log line, compact like Claude Code writes it, at 10:xx UTC on day."""
    role = "assistant" if kind == "assistant" else "user"
    line = {
        "type": kind,
        "uuid": f"{session}-{n:04d}-uuid",
        "sessionId": session,
        "timestamp": f"{day}T10:{ORDER.index(n):02d}:00Z",
        "entrypoint": "cli",
        "message": {"role": role, "content": content},
        **kw,
    }
    return json.dumps(line, separators=(",", ":")) + "\n"


def session(name: str, mistake: str, *, day: str = "2099-01-01", **kw: Any) -> str:
    """A person corrects the agent in two messages in a row, then answers its question; it uses a skill. All on day."""
    question = {
        "type": "tool_use",
        "id": "q1",
        "name": "AskUserQuestion",
        "input": {"questions": [{"question": "Which repo?"}]},
    }
    kw["day"] = day
    return "".join(
        [
            entry("user", "deploy the fix", 1, name, **kw),
            entry("assistant", text(f"Done. I {mistake}."), 2, name, **kw),
            entry("user", "no, you used the cron again, it's Airflow", 3, name, **kw),
            entry("user", "??", 9, name, **kw),  # sent right after, before the agent answered
            entry("assistant", text("Right, triggering the Airflow DAG instead."), 4, name, **kw),
            entry("user", "This session is being continued... wrong", 5, name, isCompactSummary=True, **kw),
            entry("assistant", [question], 6, name, **kw),
            entry("user", [{"type": "tool_result", "tool_use_id": "q1", "content": "data-pipelines"}], 7, name, **kw),
            entry(
                "assistant",
                [{"type": "tool_use", "id": "s1", "name": "Skill", "input": {"skill": "airflow-trigger"}}],
                8,
                name,
                **kw,
            ),
        ]
    )


def bystanders(name: str = "sessd") -> str:
    """Turns nobody typed: a task notification, a schedule, a peer session, an old log's notification.
    None of them may become a stuck moment."""
    return "".join(
        [
            entry("user", "fix the build", 1, name),
            entry("assistant", text("Fixed it."), 2, name),
            entry(
                "user",
                "<task-notification> build still broken ?? </task-notification>",
                3,
                name,
                origin={"kind": "task-notification"},
                turnOrigin="task_notification",
                promptSource="system",
            ),
            entry("assistant", text("Looking."), 4, name),
            entry("user", "wrong deploy? check it again", 5, name, turnOrigin="scheduled", promptSource="system"),
            entry("assistant", text("Checked."), 6, name),
            entry(
                "user",
                "Another Claude session sent a message: that is wrong",
                7,
                name,
                origin={"kind": "peer"},
                turnOrigin="peer",
            ),
            entry("assistant", text("Noted."), 8, name),
            entry("user", "<task-notification> undo failed ?? </task-notification>", 9, name),  # no origin fields
        ]
    )
