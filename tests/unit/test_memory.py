"""memory.py: what an agent remembers, how it recalls it (keyword, or by meaning with an embedder), and the CLI."""

import json
import sqlite3
import sys
import types
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from ai_fact import memory, paths
from tests.conftest import Sandbox


def letters(texts: Sequence[str]) -> list[list[float]]:
    """A stand-in embedder: how often a, b and c appear, so 'aaa' is nearest 'aa'."""
    return [[float(t.count(ch)) for ch in "abc"] for t in texts]


def texts(res: dict[str, Any]) -> list[str]:
    return [r["text"] for r in res["results"]]


def test_the_db_lives_in_the_data_dir_unless_overridden(
    sandbox: Sandbox, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    memory.remember("dev", "x")
    assert (sandbox.data / "index.db").is_file()
    monkeypatch.setenv("AI_FACT_DB", str(tmp_path / "other" / "mem.db"))
    memory.remember("dev", "y")
    assert (tmp_path / "other" / "mem.db").is_file()


def test_keyword_recall_newest_first_with_filters() -> None:
    assert memory.remember("dev", "fixed the null check", {"key": "PROJ-1"}, kind="output") == {
        "agent": "dev",
        "kind": "output",
        "semantic": False,
    }
    memory.remember("dev", "added the retry", {"key": "PROJ-2"}, kind="input")
    memory.remember("rev", "reviewed the null check")
    assert texts(memory.recall("dev")) == ["added the retry", "fixed the null check"]
    assert texts(memory.recall("dev", "null")) == ["fixed the null check"]
    assert texts(memory.recall("dev", "", k=1)) == ["added the retry"]
    assert texts(memory.recall("dev", kinds=["output"])) == ["fixed the null check"]
    assert texts(memory.recall("dev", since_days=1)) == ["added the retry", "fixed the null check"]
    assert texts(memory.recall("dev", since_days=-1)) == []
    assert memory.recall("dev", "null")["mode"] == "recency/keyword"


def test_space_and_topic_filter_the_knowledge_layer() -> None:
    memory.remember("__system__", "west hub", {"space": "ops", "topic": "shipping"}, kind="index")
    memory.remember("__system__", "refunds", {"space": "support", "topic": "money"}, kind="index")
    memory.remember("__system__", "loose", {}, kind="index")
    assert texts(memory.recall("__system__", space="ops")) == ["west hub"]
    assert texts(memory.recall("__system__", topic="money")) == ["refunds"]
    tree = memory.knowledge_tree()["spaces"]
    assert {s: (v["count"], list(v["topics"])) for s, v in tree.items()} == {
        "unfiled": (1, ["general"]),
        "support": (1, ["money"]),
        "ops": (1, ["shipping"]),
    }


def test_an_embedder_recalls_by_meaning() -> None:
    memory.set_embedder("letters", letters)
    assert memory.remember("dev", "aaa")["semantic"] is True
    memory.remember("dev", "bbb")
    memory.remember("dev", "ccc")
    res = memory.recall("dev", "aab", k=2)
    assert res["mode"] == "letters"
    assert [(r["text"], r["score"]) for r in res["results"]] == [("aaa", 0.894), ("bbb", 0.447)]
    assert texts(memory.recall("dev", "", k=1)) == ["ccc"], "no query: newest first, as without an embedder"


def test_a_broken_embedder_falls_back_to_keyword() -> None:
    def broken(ts: Sequence[str]) -> list[list[float]]:
        raise RuntimeError("model gone")

    memory.set_embedder("broken", broken)
    assert memory.remember("dev", "fixed the null check")["semantic"] is False
    assert memory.recall("dev", "null")["mode"] == "recency/keyword"


def test_recent_context_names_the_kind_and_ticket() -> None:
    memory.remember("dev", "fixed the null check", {"key": "PROJ-1"}, kind="output")
    memory.remember("dev", "a note")
    assert memory.recent_context("dev") == (
        "Your recent work (last 7 days):\n- [note] a note\n- [output PROJ-1] fixed the null check\n\n"
    )
    assert memory.recent_context("nobody") == ""


def test_an_old_db_without_kinds_is_migrated(sandbox: Sandbox) -> None:
    sandbox.data.mkdir()
    c = sqlite3.connect(sandbox.data / "index.db")
    c.execute(
        "CREATE TABLE memory(id INTEGER PRIMARY KEY, agent TEXT, at TEXT, ts REAL, text TEXT, meta TEXT, dim INTEGER, vec BLOB)"
    )
    c.commit()
    c.close()
    memory.remember("dev", "after the upgrade", kind="output")
    assert texts(memory.recall("dev", kinds=["output"])) == ["after the upgrade"]


def test_cli(capsys: pytest.CaptureFixture[str]) -> None:
    memory.main([])
    assert capsys.readouterr().out == memory.USAGE + "\n"
    memory.main(["status"])
    assert capsys.readouterr().out == (
        f"memory db: {paths.db_file()}\nembedder : none (recency/keyword) — install ai-fact[vector] for vector\n"
    )
    memory.main(["recall", "dev"])
    assert capsys.readouterr().out == "(dev: no memory yet)\n"
    memory.main(["remember", "dev", "fixed", "it"])
    assert json.loads(capsys.readouterr().out) == {"agent": "dev", "kind": "note", "semantic": False}
    memory.main(["recall", "dev", "fixed", "-k", "1", "--since-days", "1"])
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "# dev memory (recency/keyword):"
    assert out[1].endswith("] <note> fixed it")


@pytest.mark.parametrize(
    ("argv", "err"),
    [
        (["remember"], "need an agent name\n"),
        (["remember", "dev"], "nothing to remember\n"),
        (["forget", "dev"], "unknown command: forget\n"),
    ],
)
def test_cli_errors_exit_2(argv: list[str], err: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as e:
        memory.main(argv)
    assert e.value.code == 2
    assert capsys.readouterr().err == err


def test_an_agent_starts_with_its_recent_work_on_every_ticket(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AI_FACT_DB", str(sandbox.home / "mem.db"))
    memory.remember("dev", "fixed the null check", {"slug": "w", "key": "PROJ-1"}, kind="output")
    memory.remember("dev", "added the retry", {"slug": "w", "key": "PROJ-2"}, kind="output")
    ctx = memory.recent_context("dev")
    assert "[output PROJ-1] fixed the null check" in ctx, ctx
    assert "[output PROJ-2] added the retry" in ctx, ctx


def test_recent_context_adds_what_is_relevant_to_the_step_once() -> None:
    memory.set_embedder("letters", letters)
    memory.remember("dev", "aaa old", {"key": "PROJ-1"}, kind="output")
    memory.remember("dev", "bbb new")
    assert memory.recent_context("dev", "aaa", recent_k=1, rel_k=2) == (
        "Your recent work (last 7 days):\n- [note] bbb new\n\nRelevant from your memory:\n- [PROJ-1] aaa old\n\n"
    ), "the newest is listed once, under recent work"


def test_a_memory_is_capped_and_an_empty_one_is_not_embedded() -> None:
    memory.set_embedder("letters", letters)
    memory.remember("dev", "a" * (memory.MAX_TEXT + 5))
    assert texts(memory.recall("dev")) == ["a" * memory.MAX_TEXT]
    assert memory.remember("dev", "")["semantic"] is False


def test_an_embedder_that_fails_at_query_time_falls_back_to_keyword() -> None:
    calls: list[Sequence[str]] = []

    def flaky(ts: Sequence[str]) -> list[list[float]]:
        calls.append(ts)
        if len(calls) > 1:
            raise RuntimeError("model gone")
        return letters(ts)

    memory.set_embedder("flaky", flaky)
    memory.remember("dev", "fixed the null check")
    res = memory.recall("dev", "null")
    assert (res["mode"], texts(res)) == ("recency/keyword", ["fixed the null check"])


def test_by_meaning_only_embedded_memories_are_scored() -> None:
    memory.remember("dev", "aaa from before the embedder")
    memory.set_embedder("letters", letters)
    memory.remember("dev", "bbb")
    assert texts(memory.recall("dev", "aaa")) == ["bbb"]
    assert memory._cos([0.0, 0.0], [1.0, 2.0]) == 0.0


def test_cli_recall_shows_each_score(capsys: pytest.CaptureFixture[str]) -> None:
    memory.set_embedder("letters", letters)
    memory.remember("dev", "aaa", kind="output")
    memory.main(["recall", "dev", "aab"])
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "# dev memory (letters):", out
    assert out[1].endswith("] <output> 0.89 aaa"), out
    memory.main(["status"])
    assert capsys.readouterr().out.endswith("embedder : letters\n")


class Encoder:
    """Stands in for a local model: encode/embed turn texts into letter counts."""

    def __init__(self, *args: Any) -> None:
        self.args = args

    def encode(self, ts: list[str]) -> list[list[float]]:
        return letters(ts)

    embed = encode


@pytest.fixture
def no_embedder_yet(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setattr(memory, "_resolved", False)
    for name in ("model2vec", "fastembed", "sentence_transformers"):
        monkeypatch.setitem(sys.modules, name, None)  # None: importing it fails, as when it is not installed
    return monkeypatch


def fake_module(**attrs: Any) -> types.ModuleType:
    m = types.ModuleType("fake")
    m.__dict__.update(attrs)
    return m


def test_with_no_embedder_installed_recall_is_keyword_and_it_looks_once(no_embedder_yet: pytest.MonkeyPatch) -> None:
    assert memory.get_embedder() is None
    no_embedder_yet.setitem(sys.modules, "fastembed", fake_module(TextEmbedding=Encoder))
    assert memory.get_embedder() is None, "looked once per process"


def test_the_first_embedder_that_imports_is_used(no_embedder_yet: pytest.MonkeyPatch) -> None:
    loaded: list[tuple[Any, ...]] = []

    class Model(Encoder):
        @classmethod
        def from_pretrained(cls, name: str) -> "Model":
            loaded.append((name,))
            return cls()

    no_embedder_yet.setenv("AI_FACT_MODEL", "some/model")
    no_embedder_yet.setitem(sys.modules, "sentence_transformers", fake_module(SentenceTransformer=Encoder))
    no_embedder_yet.setitem(sys.modules, "fastembed", fake_module(TextEmbedding=Encoder))
    no_embedder_yet.setitem(sys.modules, "model2vec", fake_module(StaticModel=Model))
    emb = memory.get_embedder()
    assert emb is not None
    assert emb[0] == "model2vec"
    assert loaded == [("some/model",)]
    assert emb[1](["ab"]) == [[1.0, 1.0, 0.0]]


@pytest.mark.parametrize(
    ("installed", "name"),
    [
        ({"fastembed": "TextEmbedding"}, "fastembed"),
        ({"sentence_transformers": "SentenceTransformer"}, "sentence-transformers"),
    ],
)
def test_the_next_embedder_is_tried_when_one_is_missing(
    no_embedder_yet: pytest.MonkeyPatch, installed: dict[str, str], name: str
) -> None:
    for module, cls in installed.items():
        no_embedder_yet.setitem(sys.modules, module, fake_module(**{cls: Encoder}))
    emb = memory.get_embedder()
    assert emb is not None
    assert emb[0] == name
    assert emb[1](["c"]) == [[0.0, 0.0, 1.0]]
