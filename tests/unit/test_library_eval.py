"""library.search on a test set, tests/fixtures/library_eval/: 30 sample playbooks, 40 cases that name the one that
fits, and 8 that no playbook fits. A case is a step's text and a ticket's (steps like the starter workflows' own),
searched together, as an agent holds them once it has read the ticket. Each test asserts what was measured when search
last changed, as floors: a change that makes search worse fails."""

import contextlib
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

from ai_fact import library, memory, paths

SET = Path(__file__).resolve().parents[1] / "fixtures" / "library_eval"
CASES: dict[str, list[dict[str, str]]] = json.loads((SET / "cases.json").read_text())
MODEL = os.environ.get(paths.MODEL_ENV) or paths.DEFAULT_MODEL  # read at import: the sandbox unsets it in each test


def measure() -> tuple[int, int]:
    """How many fit cases find their playbook in the top 5, and how many no-fit cases get any list."""
    shutil.copytree(SET / "skills", paths.skills_dir())

    def top5(case: dict[str, Any]) -> list[str]:
        return [x["slug"] for x in library.search(f"{case['step']}\n{case['ticket']}", 5)]

    hits = sum(c["slug"] in top5(c) for c in CASES["fit"])
    listed = sum(bool(top5(c)) for c in CASES["none"])
    print(f"top-5 hits {hits}/{len(CASES['fit'])}, no-fit cases given a list {listed}/{len(CASES['none'])}")
    return hits, listed


def test_the_test_set_is_40_cases_that_fit_a_sample_playbook_and_8_that_fit_none() -> None:
    slugs = {f.parent.name for f in (SET / "skills").glob("*/SKILL.md")}
    assert (len(slugs), len(CASES["fit"]), len(CASES["none"])) == (30, 40, 8)
    assert {c["slug"] for c in CASES["fit"]} == slugs, "every sample playbook fits some case"


def test_word_search_on_the_test_set() -> None:
    hits, listed = measure()
    assert hits >= 38, "fewer cases find their playbook in the top 5 than when search last changed"
    # all 8 no-fit cases get a list today, from a word they share with a playbook: this floor cannot fail yet
    assert listed <= 8, "more no-fit cases get a list than when search last changed"


def test_meaning_and_word_search_on_the_test_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only where model2vec is installed (the vector extra) and the model loads with no network: AI_FACT_MODEL, else
    the default, from the Hugging Face cache."""
    if importlib.util.find_spec("model2vec") is None:
        pytest.skip("model2vec is not installed")
    monkeypatch.setenv(paths.MODEL_ENV, MODEL)
    for later in ("fastembed", "sentence_transformers"):  # tried after model2vec, and they may download a model
        monkeypatch.setitem(sys.modules, later, None)
    monkeypatch.setattr(memory, "_resolved", False)
    if memory.get_embedder() is None:
        pytest.skip(f"{MODEL} did not load with no network")
    hits, listed = measure()
    with contextlib.closing(library._conn()) as c:  # what the floor keeps out: a meaning match for a no-fit case
        near = sum(bool(library._near(c, f"{x['step']}\n{x['ticket']}", set())) for x in CASES["none"])
    print(f"no-fit cases given a meaning match {near}/{len(CASES['none'])}")
    assert hits >= 38, "fewer cases find their playbook in the top 5 than when search last changed"
    assert listed <= 8, "more no-fit cases get a list than when search last changed"  # as by words: all 8 today
    assert near <= 0, "more no-fit cases get a meaning match than when FLOOR was set"
