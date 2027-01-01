"""The starter examples `ai-fact setup` seeds: generic, complete, and every reference inside them resolves."""

import json
import re
from typing import Any

import pytest

from ai_fact import paths


@pytest.fixture(scope="module")
def seed() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(paths.seed_file().read_text())
    return data


def test_counts_and_top_level_keys(seed: dict[str, Any]) -> None:
    assert list(seed) == ["scripts", "trackerBase", "timeZone", "tasks", "playbooks", "agents", "workflows", "skills"]
    assert (len(seed["playbooks"]), len(seed["agents"]), len(seed["workflows"])) == (6, 5, 5)
    assert seed["scripts"] == "ai-fact connector"
    assert seed["trackerBase"] == ""  # no ticket links by default
    assert seed["timeZone"] == ""  # no time-zone sentence in the prompts by default


@pytest.mark.parametrize(
    "pattern",
    [
        r"\bC0[0-9A-Z]{8,}\b",
        r"\bU0[0-9A-Z]{8,}\b",
        r"[\w.+-]+@[\w-]+\.\w",
        r"/Users/|/home/",
        r"atlassian\.net",
        r"~/ai-fact(?!\w)",
        r"python3 -I",
    ],
)
def test_nothing_personal_or_from_the_old_layout(pattern: str) -> None:
    assert not re.findall(pattern, paths.seed_file().read_text())


def test_every_reference_resolves(seed: dict[str, Any]) -> None:
    playbooks = {p["id"] for p in seed["playbooks"]}
    agents = {a["id"] for a in seed["agents"]}
    assert all(set(a["playbookIds"]) <= playbooks for a in seed["agents"])
    assert all(s["who"] in agents | {"human"} for w in seed["workflows"] for s in w["steps"])
    assert all(p["output"] == "~/.ai-fact/logs" for p in seed["playbooks"])
    for w in seed["workflows"]:
        if w["loop"]["from"]:
            assert 1 <= int(w["loop"]["from"]) <= int(w["loop"]["to"]) <= len(w["steps"]), w["id"]
