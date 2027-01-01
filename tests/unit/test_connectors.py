"""The MySQL, Postgres and Temporal read-only gates: each old `--selfcheck` assert as a case, plus how each
connector calls its client. The clients are faked: subprocess.run records the argv and answers."""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from ai_fact.connectors import mysql, postgres, temporal


@pytest.mark.parametrize(
    ("sql", "ok"),
    [
        ("SELECT * FROM t WHERE note='please update now' LIMIT 1", True),
        ("  with x as (select 1) select * from x", True),
        ("UPDATE t SET x=1", False),
        ("SELECT 1; DROP TABLE t", False),
        ("SELECT * FROM t INTO OUTFILE '/tmp/x'", False),
    ],
)
def test_mysql_selfcheck_cases(sql: str, ok: bool) -> None:
    assert mysql.is_read_only(sql) is ok


@pytest.mark.parametrize(
    ("sql", "ok"),
    [
        ("SELECT * FROM t WHERE note='copy this' LIMIT 1", True),
        ("COPY t TO '/tmp/x'", False),
        ("DELETE FROM t", False),
        ("SELECT 1; DROP TABLE t", False),
    ],
)
def test_postgres_selfcheck_cases(sql: str, ok: bool) -> None:
    assert postgres.is_read_only(sql) is ok


@pytest.mark.parametrize(
    ("args", "ok"),
    [
        (["workflow", "list"], True),
        (["schedule", "describe", "--schedule-id", "s"], True),
        (["workflow", "terminate", "--workflow-id", "w"], False),
        (["schedule", "delete"], False),
        (["env"], False),
    ],
)
def test_temporal_selfcheck_cases(args: list[str], ok: bool) -> None:
    assert temporal.allowed(args) is ok


@pytest.mark.parametrize("mod", [mysql, postgres, temporal])
def test_selfcheck_command_prints_ok(mod: Any, capsys: pytest.CaptureFixture[str]) -> None:
    mod.main(["--selfcheck"])
    assert capsys.readouterr().out == "selfcheck OK\n"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Each connector's subprocess.run: records the argv, prints rows, exits 0."""
    calls: list[list[str]] = []

    def run(argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="rows\n", stderr="")

    monkeypatch.setattr(subprocess, "run", run)  # the module all three connectors call
    return calls


def exit_code(fn: Any, argv: list[str]) -> Any:
    with pytest.raises(SystemExit) as e:
        fn(argv)
    return e.value.code


def test_mysql_runs_one_read_with_the_cnf_login(
    client: list[list[str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MYSQL_CNF", str(tmp_path / "none.cnf"))
    assert exit_code(mysql.main, ["SELECT", "1"]) == 0
    (tmp_path / "my.cnf").write_text("[client]\n")
    monkeypatch.setenv("MYSQL_CNF", str(tmp_path / "my.cnf"))
    assert exit_code(mysql.main, ["SELECT 2"]) == 0
    assert client == [
        ["mysql", "--batch", "-e", "SELECT 1"],
        ["mysql", f"--defaults-extra-file={tmp_path / 'my.cnf'}", "--batch", "-e", "SELECT 2"],
    ]
    assert capsys.readouterr().out == "rows\nrows\n"


def test_postgres_adds_the_dsn_when_set(client: list[list[str]], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PG_DSN", raising=False)
    assert exit_code(postgres.main, ["SELECT 1"]) == 0
    monkeypatch.setenv("PG_DSN", "postgresql://ro@db/app")
    assert exit_code(postgres.main, ["SELECT 1"]) == 0
    assert client == [
        ["psql", "-X", "-A", "-P", "pager=off", "-c", "SELECT 1"],
        ["psql", "-X", "-A", "-P", "pager=off", "postgresql://ro@db/app", "-c", "SELECT 1"],
    ]


def test_temporal_passes_the_read_verbs_through(client: list[list[str]]) -> None:
    assert exit_code(temporal.main, ["workflow", "list", "-o", "json"]) == 0
    assert client == [["temporal", "workflow", "list", "-o", "json"]]


@pytest.mark.parametrize(
    ("mod", "argv", "message"),
    [
        (mysql, [], 'usage: ai-fact connector mysql "SELECT ..."'),
        (mysql, ["DROP TABLE t"], "refused: read-only connector (one SELECT/SHOW/DESCRIBE/EXPLAIN statement only)"),
        (postgres, [], 'usage: ai-fact connector postgres "SELECT ..."'),
        (postgres, ["VACUUM"], "refused: read-only connector (one SELECT/WITH/EXPLAIN statement only)"),
        (temporal, ["workflow", "terminate"], "refused: read-only connector"),
    ],
)
def test_refusals_never_reach_the_client(mod: Any, argv: list[str], message: str, client: list[list[str]]) -> None:
    assert str(exit_code(mod.main, argv)).startswith(message)
    assert client == []


@pytest.mark.parametrize(
    ("mod", "argv", "message"),
    [
        (mysql, ["SELECT 1"], "mysql client not found"),
        (postgres, ["SELECT 1"], "psql not found"),
        (temporal, ["workflow", "list"], "temporal CLI not found"),
    ],
)
def test_a_missing_client_says_so(mod: Any, argv: list[str], message: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(*a: Any, **k: Any) -> None:
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "run", missing)
    assert str(exit_code(mod.main, argv)).startswith(message)


# ---------- every refusal ----------

MYSQL_WRITES = "INSERT UPDATE DELETE REPLACE MERGE DROP TRUNCATE CREATE ALTER RENAME GRANT REVOKE CALL LOAD SET USE LOCK UNLOCK HANDLER START COMMIT OUTFILE DUMPFILE"
PG_WRITES = "INSERT UPDATE DELETE MERGE DROP TRUNCATE CREATE ALTER RENAME GRANT REVOKE CALL COPY LOCK SET VACUUM REINDEX CLUSTER BEGIN COMMIT DO"


@pytest.mark.parametrize(
    ("mod", "word"), [(mysql, w) for w in MYSQL_WRITES.split()] + [(postgres, w) for w in PG_WRITES.split()]
)
def test_each_write_word_is_refused_anywhere_in_any_case(mod: Any, word: str) -> None:
    assert not mod.is_read_only(f"SELECT 1 {word} x")
    assert not mod.is_read_only(f"select 1 {word.lower()} x")
    assert not mod.is_read_only(f"{word} x")


@pytest.mark.parametrize(
    ("mod", "sql"),
    [
        *[
            (mysql, s)
            for s in (
                "SELECT 1",
                "SHOW TABLES",
                "DESCRIBE t",
                "DESC t",
                "EXPLAIN SELECT 1",
                "WITH x AS (SELECT 1) SELECT 1",
            )
        ],
        *[
            (postgres, s)
            for s in (
                "SELECT 1",
                "SHOW search_path",
                "EXPLAIN SELECT 1",
                "WITH x AS (SELECT 1) SELECT 1",
                "TABLE t",
                "VALUES (1)",
            )
        ],
        (mysql, "SELECT 1;"),
        (postgres, "SELECT 1;  "),
        (mysql, "SELECT updated_at, created FROM t"),
        (postgres, "SELECT deleted_at FROM t"),
    ],
)
def test_one_read_statement_is_allowed(mod: Any, sql: str) -> None:
    assert mod.is_read_only(sql)


@pytest.mark.parametrize(
    ("mod", "sql"),
    [
        (mysql, "SELECT 'drop it; now', \"update\", `delete` FROM t"),
        (mysql, "SELECT 'it\\'s an update' FROM t"),
        (mysql, "SELECT 1 -- drop it; now"),
        (mysql, "SELECT 1 # drop it; now"),
        (mysql, "SELECT 1 /* drop it;\n now */"),
        (postgres, "SELECT 'drop it; now', \"delete\" FROM t"),
        (postgres, "SELECT 1 -- copy it; now"),
        (postgres, "SELECT 1 /* vacuum it;\n now */"),
    ],
)
def test_a_write_word_or_a_semicolon_in_a_string_or_comment_is_not_a_statement(mod: Any, sql: str) -> None:
    assert mod.is_read_only(sql)


@pytest.mark.parametrize(
    ("mod", "sql"),
    [
        (mysql, "SELECT 1; SELECT 2"),
        (postgres, "SELECT 1; SELECT 2"),
        (mysql, "VALUES ROW(1)"),
        (mysql, "TABLE t"),
        (postgres, "DESC t"),
        (mysql, ""),
        (postgres, "   "),
    ],
)
def test_two_statements_or_another_verb_is_refused(mod: Any, sql: str) -> None:
    assert not mod.is_read_only(sql)


@pytest.mark.xfail(strict=True, reason="known gap in the SQL gate (see open issues); drop this mark once it is fixed")
@pytest.mark.parametrize(
    ("mod", "sql"),
    [
        pytest.param(postgres, r"SELECT 'a\'; DROP TABLE t; --'", id="postgres: a backslash does not end a string"),
        pytest.param(postgres, "SELECT $$'$$; DROP TABLE t; --'", id="postgres: a quote inside dollar quotes"),
        pytest.param(mysql, "SELECT 1 --1; DROP TABLE t", id="mysql: -- with no space is not a comment"),
        pytest.param(mysql, "SELECT * FROM t /*!INTO OUTFILE '/tmp/x'*/", id="mysql: a /*! comment */ runs"),
    ],
)
def test_a_write_hidden_where_the_database_does_not_hide_it_is_refused(mod: Any, sql: str) -> None:
    assert not mod.is_read_only(sql)


TEMPORAL_READS = [
    ["workflow", "list"],
    ["workflow", "describe"],
    ["workflow", "show"],
    ["workflow", "count"],
    ["workflow", "query"],
    ["schedule", "list"],
    ["schedule", "describe"],
    ["task-queue", "describe"],
    ["batch", "list"],
    ["operator", "cluster", "describe"],
    ["env", "get"],
    ["env", "list"],
]


@pytest.mark.parametrize("args", TEMPORAL_READS)
def test_temporal_read_verbs_are_allowed(args: list[str]) -> None:
    assert temporal.allowed([*args, "--namespace", "x"])


@pytest.mark.parametrize(
    "args",
    [
        *[["workflow", v] for v in ("start", "execute", "signal", "update", "terminate", "cancel", "reset", "delete")],
        *[["schedule", v] for v in ("create", "update", "delete", "toggle", "trigger", "backfill")],
        ["batch", "terminate"],
        ["task-queue", "update-build-ids"],
        ["operator", "namespace", "create"],
        ["operator", "search-attribute", "create"],
        ["env", "set"],
        ["env", "delete"],
        ["list", "workflow"],
        ["workflow"],
        [],
    ],
)
def test_temporal_everything_else_is_refused(args: list[str]) -> None:
    assert not temporal.allowed(args)


@pytest.mark.xfail(
    strict=True, reason="known gap in the Temporal gate (see open issues); drop this mark once it is fixed"
)
@pytest.mark.parametrize("verb", ["remove", "upsert"])
def test_temporal_cluster_changes_are_refused(verb: str) -> None:
    assert not temporal.allowed(["operator", "cluster", verb, "--name", "x"])


@pytest.mark.parametrize(("mod", "argv"), [(mysql, ["SELECT 1"]), (postgres, ["SELECT 1"])])
def test_a_failed_query_prints_the_clients_error_and_exits_with_its_code(
    mod: Any, argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def denied(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        assert kw["timeout"] == 120
        assert kw["capture_output"]
        return subprocess.CompletedProcess(cmd, 3, stdout="partial\n", stderr="ERROR: access denied\n")

    monkeypatch.setattr(subprocess, "run", denied)
    assert exit_code(mod.main, argv) == 3
    assert capsys.readouterr() == ("partial\n", "ERROR: access denied\n")


def test_mysql_reads_its_login_from_my_cnf_by_default(
    client: list[list[str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MYSQL_CNF", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".my.cnf").write_text("[client]\n")
    assert exit_code(mysql.main, ["SELECT", "1"]) == 0
    assert client == [["mysql", f"--defaults-extra-file={tmp_path / '.my.cnf'}", "--batch", "-e", "SELECT 1"]]
