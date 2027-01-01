"""knowledge.py: the system-wide index agents and playbooks add to and search (`ai-fact knowledge`)."""

import json

import pytest

from ai_fact import knowledge, memory, paths


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> str:
    knowledge.main(list(argv))
    return capsys.readouterr().out


def test_add_then_search_tree_and_status(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(capsys, "search", "x") == "(nothing indexed yet)\n"
    assert run(capsys, "tree") == "(knowledge layer is empty — playbooks fill it as they run)\n"
    added = run(capsys, "add", "orders", "ship", "west", "--space", "ops", "--topic", "shipping", "--source", "wiki")
    assert json.loads(added) == {"agent": "__system__", "kind": "index", "semantic": False}
    run(capsys, "add", "refunds take 3 days", "--space", "support", "--ref", "https://example.com/r", "--tags", "a,b")
    out = run(capsys, "search", "orders").splitlines()
    assert out[0] == "# system index (recency/keyword):"
    assert out[1].endswith("] <wiki> orders ship west")
    assert run(capsys, "search", "refunds", "--space", "support", "-k", "1", "--since-days", "1").endswith(
        "] refunds take 3 days  (https://example.com/r)\n"
    )
    assert run(capsys, "search", "refunds", "--topic", "shipping") == "(nothing indexed yet)\n"
    assert run(capsys, "tree") == "support  (1)\n  └─ general  (1)\nops  (1)\n  └─ shipping  (1)\n"
    assert run(capsys, "status") == f"index db: {paths.db_file()}\nembedder: none (recency/keyword)\n"


def test_no_command_prints_the_usage(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(capsys) == f"{knowledge.__doc__}\n"


@pytest.mark.parametrize(("argv", "err"), [(["add"], "nothing to index\n"), (["drop"], "unknown command: drop\n")])
def test_errors_exit_2(argv: list[str], err: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as e:
        knowledge.main(argv)
    assert e.value.code == 2
    assert capsys.readouterr().err == err


def test_with_an_embedder_search_shows_each_score(capsys: pytest.CaptureFixture[str]) -> None:
    memory.set_embedder("letters", lambda ts: [[float(t.count(ch)) for ch in "abc"] for t in ts])
    run(capsys, "add", "aaa", "--source", "wiki", "--ref", "r1")
    run(capsys, "add", "bbb")
    out = run(capsys, "search", "aab").splitlines()
    assert out[0] == "# system index (letters):"
    assert out[1].endswith("] <wiki> 0.89 aaa  (r1)"), out
    assert out[2].endswith("] 0.45 bbb"), out
    assert run(capsys, "status").endswith("embedder: letters\n")


def test_search_keeps_the_newest_k_and_finds_by_topic(capsys: pytest.CaptureFixture[str]) -> None:
    for n in range(14):
        run(capsys, "add", f"note {n}", "--topic", "even" if n % 2 == 0 else "odd")
    assert len(run(capsys, "search").splitlines()) == 1 + 12, "12 by default"
    assert [ln.rsplit("] ", 1)[1] for ln in run(capsys, "search", "-k", "2").splitlines()[1:]] == ["note 13", "note 12"]
    found = [
        ln.rsplit("] ", 1)[1] for ln in run(capsys, "search", "note", "--topic", "even", "-k", "3").splitlines()[1:]
    ]
    assert found == ["note 12", "note 10", "note 8"]


def test_an_entry_is_one_memory_of_the_system_scope(capsys: pytest.CaptureFixture[str]) -> None:
    run(capsys, "add", "west", "hub", "--space", "ops", "--tags", "a,b")
    [r] = memory.recall(knowledge.SCOPE)["results"]
    assert (r["text"], r["kind"], r["meta"]) == (
        "west hub",
        "index",
        {"source": "", "ref": "", "tags": "a,b", "space": "ops", "topic": ""},
    )
    assert memory.recall("dev")["results"] == [], "no agent's own memory"
