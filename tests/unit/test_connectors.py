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


READ_ONLY_SESSION = (
    "--init-command=SET SESSION TRANSACTION READ ONLY"  # the server refuses a table write the gate missed
)
UTF8 = "--default-character-set=utf8mb4"  # over a cnf's gbk or big5: the client cuts statements where the gate does
NO_NAMED = "--skip-named-commands"  # over a cnf's named-commands: `source` on any line runs a file of SQL
PINS = [UTF8, NO_NAMED, READ_ONLY_SESSION, "--batch"]


def test_mysql_runs_one_read_with_the_cnf_login(
    client: list[list[str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MYSQL_CNF", str(tmp_path / "none.cnf"))
    assert exit_code(mysql.main, ["SELECT", "1"]) == 0
    (tmp_path / "my.cnf").write_text("[client]\n")
    monkeypatch.setenv("MYSQL_CNF", str(tmp_path / "my.cnf"))
    assert exit_code(mysql.main, ["SELECT 2"]) == 0
    assert client == [
        ["mysql", *PINS, "-e", "SELECT 1"],
        ["mysql", f"--defaults-extra-file={tmp_path / 'my.cnf'}", *PINS, "-e", "SELECT 2"],
    ]  # the defaults file stays first: mysql reads it nowhere else
    assert capsys.readouterr().out == "rows\nrows\n"


@pytest.mark.parametrize("line", ["source /tmp/x.sql", "system touch /tmp/x", "tee /tmp/x"])
def test_mysql_a_named_command_on_a_later_line_reaches_the_client_only_as_text(
    client: list[list[str]], monkeypatch: pytest.MonkeyPatch, line: str
) -> None:
    """The gate passes it (no write word, no ;), so the client is told to read a later line as SQL, not a command."""
    monkeypatch.setenv("MYSQL_CNF", "/nonexistent.cnf")
    assert exit_code(mysql.main, [f"SELECT 1,\n{line}"]) == 0
    assert client == [["mysql", *PINS, "-e", f"SELECT 1,\n{line}"]]


def test_postgres_adds_the_dsn_when_set(client: list[list[str]], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PG_DSN", raising=False)
    assert exit_code(postgres.main, ["SELECT 1"]) == 0
    monkeypatch.setenv("PG_DSN", "postgresql://ro@db/app")
    assert exit_code(postgres.main, ["SELECT 1"]) == 0
    assert client == [
        ["psql", "-X", "-A", "-q", "-P", "pager=off", "-c", PG_READ_ONLY, "-c", "SELECT 1"],
        ["psql", "-X", "-A", "-q", "-P", "pager=off", "postgresql://ro@db/app", "-c", PG_READ_ONLY, "-c", "SELECT 1"],
    ]


PG_READ_ONLY = "SET default_transaction_read_only = on"  # psql runs each -c in turn, in one session


def test_postgres_sets_read_only_once_connected_whatever_the_dsn_or_pgoptions_say(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A PG_DSN's options= beat PGOPTIONS, so only a SET after connecting is sure to hold."""
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def run(argv: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        calls.append((argv, kw))
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    dsn = "postgresql://ro@db/app?options=-c%20default_transaction_read_only%3Doff"
    monkeypatch.setenv("PG_DSN", dsn)
    monkeypatch.setenv("PGOPTIONS", "-c search_path=app")
    assert exit_code(postgres.main, ["SELECT 1"]) == 0
    [(argv, kw)] = calls
    assert argv[5:] == ["pager=off", dsn, "-c", PG_READ_ONLY, "-c", "SELECT 1"]
    assert "env" not in kw  # psql reads the caller's login and PGOPTIONS from the environment it inherits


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


def argv_text(raw: bytes) -> str:
    """An argument that is not UTF-8, as Python hands it to the connector: each such byte a surrogate."""
    return raw.decode("utf-8", "surrogateescape")


MYSQL_WRITES = "INSERT UPDATE DELETE REPLACE MERGE DROP TRUNCATE CREATE ALTER RENAME GRANT REVOKE CALL LOAD SET USE LOCK UNLOCK HANDLER START COMMIT OUTFILE DUMPFILE"
PG_WRITES = "INSERT UPDATE DELETE MERGE DROP TRUNCATE CREATE ALTER RENAME GRANT REVOKE CALL COPY LOCK SET VACUUM REINDEX CLUSTER BEGIN COMMIT DO INTO"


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
        (mysql, "SELECT 'it''s an update' FROM t"),
        (mysql, "SELECT 1 -- drop it; now"),
        (mysql, "SELECT 1 # drop it; now"),
        (mysql, "SELECT 1 /* drop it;\n now */"),
        (postgres, "SELECT 'drop it; now', \"delete\" FROM t"),
        (postgres, "SELECT 1 -- copy it; now"),
        (postgres, "SELECT 1 /* vacuum it;\n now */"),
        (mysql, "SELECT 'a''b; drop', \"c\"\"d; drop\", `e``f; drop` FROM t"),
        (mysql, "SELECT '中文; drop', `name` FROM t WHERE x = 'ü'"),
        (mysql, "SELECT id, # drop it;\n name FROM t"),
        (mysql, "SELECT id,\n-- drop it;\nname FROM t"),
        (mysql, "SELECT 1 --\tdrop it;"),
        (mysql, "SELECT 1 --"),
        (postgres, "SELECT E'it\\'s a drop; now', e'\\\\'"),
        (postgres, "SELECT 'C:/dir', 'it''s; drop', '中文; drop'"),
        (postgres, "SELECT $$it's; drop$$, $f$ a $$; drop $f$"),
        (postgres, "SELECT 'a; drop'\n'b; drop'"),
        (postgres, "SELECT /* a /* nested; drop */ comment */ 1"),
        (postgres, 'SELECT price$usd, "x""y; drop" FROM t'),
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


@pytest.mark.parametrize(
    ("mod", "sql"),
    [
        pytest.param(postgres, r"SELECT 'a\'; DROP TABLE t; --'", id="postgres: a backslash does not end a string"),
        pytest.param(postgres, "SELECT $$'$$; DROP TABLE t; --'", id="postgres: a quote inside dollar quotes"),
        pytest.param(postgres, "SELECT $a$ $$ $a$; DROP TABLE t", id="postgres: $tag$ ends only at its own tag"),
        pytest.param(postgres, "SELECT $fn$'$fn$; DROP TABLE t; --'", id="postgres: a quote inside tagged quotes"),
        pytest.param(postgres, r"SELECT E'a\''; DROP TABLE t; --'", id="postgres: E'..' ends after an escaped quote"),
        pytest.param(postgres, r"SELECT e'\\'; DROP TABLE t", id="postgres: e'..' with an escaped backslash"),
        pytest.param(postgres, "SELECT E'x'\n'\\''; DROP TABLE t; --'", id="postgres: an E'..' continued on a line"),
        pytest.param(postgres, r"SELECT 1e'a\''; DROP TABLE t; --'", id="postgres: E'..' straight after a number"),
        pytest.param(postgres, "SELECT B'1''; DROP TABLE t; --'", id="postgres: '' ends a bit string"),
        pytest.param(postgres, r"SELECT U&'a\'; DROP TABLE t; --'", id="postgres: no backslash escape in U&'..'"),
        pytest.param(postgres, "SELECT /* /* */ */ 1; DROP TABLE t", id="postgres: comments nest"),
        pytest.param(postgres, "SELECT 1 -- x\r; DROP TABLE t", id="postgres: a -- comment ends at \\r"),
        pytest.param(postgres, "SELECT a$$; DROP TABLE t; --$$", id="postgres: a $ inside a name quotes nothing"),
        pytest.param(postgres, "SELECT * INTO evil FROM t", id="postgres: SELECT INTO makes a table"),
        pytest.param(postgres, "SELECT 'x", id="postgres: a string that never ends"),
        pytest.param(postgres, "SELECT $$x", id="postgres: a dollar quote that never ends"),
        pytest.param(postgres, "SELECT 1 /* x", id="postgres: a comment that never ends"),
        pytest.param(mysql, "SELECT 1 --1; DROP TABLE t", id="mysql: -- with no space is not a comment"),
        pytest.param(mysql, "SELECT * FROM t /*!INTO OUTFILE '/tmp/x'*/", id="mysql: a /*! comment */ runs"),
        pytest.param(mysql, "SELECT 1 /*!50000 ; DROP TABLE t */", id="mysql: a versioned /*! comment"),
        pytest.param(mysql, "SELECT 1 /*M!100000 ; DROP TABLE t */", id="mysql: a MariaDB /*M! comment"),
        pytest.param(mysql, "SELECT /*+ BKA(`*/ 'x`) */ 1; DROP TABLE t", id="mysql: a /*+ hint has its own rules"),
        pytest.param(mysql, "SELECT 1 \\! touch /tmp/x", id="mysql: the client runs \\! in a shell"),
        pytest.param(mysql, "SELECT 1 \\g DROP TABLE t", id="mysql: the client ends a statement at \\g"),
        pytest.param(mysql, 'SELECT "a\\"; DROP TABLE t; -- "', id="mysql: no backslash escape under ANSI_QUOTES"),
        pytest.param(mysql, "SELECT `a\\`; DROP TABLE t; -- `", id="mysql: the server takes no escape in `names`"),
        pytest.param(mysql, "SELECT 1 --\x01; DROP TABLE t", id="mysql: --<control> is a comment to the server only"),
        pytest.param(mysql, "SELECT 1\n--x'\n; DROP TABLE t; -- '", id="mysql: the client drops a line starting --"),
        pytest.param(mysql, "SELECT 1 /*\n#*/ '\n*/ ; DROP TABLE t; -- '", id="mysql: and one inside a /* comment"),
        pytest.param(mysql, "SELECT 1 -- x\n; DROP TABLE t", id="mysql: a comment ends at the line"),
        pytest.param(mysql, "SELECT 1 INTO DUMPFILE '/tmp/x'", id="mysql: INTO DUMPFILE writes a file"),
        pytest.param(mysql, "SELECT 1--1", id="mysql: --x is refused even as two minuses"),
        pytest.param(mysql, "SELECT 'x", id="mysql: a string that never ends"),
        pytest.param(mysql, "SELECT 1 /* x", id="mysql: a comment that never ends"),
        pytest.param(
            mysql,
            r"SELECT 'a\'; SET SESSION TRANSACTION READ WRITE; DROP TABLE t; -- '",
            id="mysql: NO_BACKSLASH_ESCAPES ends a string at its backslash",
        ),
        pytest.param(mysql, r"SELECT 'it\'s an update' FROM t", id="mysql: so a backslash is refused anywhere"),
        pytest.param(mysql, r"SELECT 'a\\' FROM t", id="mysql: an escaped backslash too"),
        pytest.param(mysql, r"SELECT 1 FROM t WHERE x LIKE 'a\_b'", id="mysql: and one in a LIKE pattern"),
        pytest.param(mysql, argv_text(b"SELECT '\xbf\\'; DROP TABLE t; -- '"), id="mysql: in GBK 0xbf takes the \\"),
        pytest.param(mysql, argv_text(b"SELECT \xbf`; DROP TABLE t; -- `"), id="mysql: and a backtick"),
        pytest.param(mysql, "SELECT `中`, '`; DROP TABLE t; -- '", id="mysql: so does a UTF-8 character's last byte"),
        pytest.param(
            postgres,
            r"SELECT 'a\' , ' ; COMMIT; BEGIN READ WRITE; DROP TABLE t; COMMIT; -- '",
            id="postgres: with standard_conforming_strings off a backslash escapes in '..'",
        ),
        pytest.param(postgres, r"SELECT 'C:\dir', 'it''s; drop'", id="postgres: so a backslash in '..' is refused"),
        pytest.param(postgres, argv_text(b"SELECT E'\xbf\\'; DROP TABLE t; --'"), id="postgres: in BIG5 0xbf takes it"),
        pytest.param(postgres, "SELECT E'中\\'; DROP TABLE t; --'", id="postgres: an E'..' holds ASCII only"),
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
    ["operator", "cluster", "health"],
    ["operator", "cluster", "list"],
    ["operator", "cluster", "system"],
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
        ["env", "get"],  # prints the stored API key
        ["list", "workflow"],
        ["workflow"],
        [],
    ],
)
def test_temporal_everything_else_is_refused(args: list[str]) -> None:
    assert not temporal.allowed(args)


@pytest.mark.parametrize("verb", ["remove", "upsert"])
def test_temporal_cluster_changes_are_refused(verb: str) -> None:
    assert not temporal.allowed(["operator", "cluster", verb, "--name", "x"])


@pytest.mark.parametrize(
    "args",
    [
        pytest.param(["operator", "cluster"], id="the group alone"),
        pytest.param(["operator", "cluster", "--address", "a", "remove"], id="a flag before the subcommand"),
        pytest.param(["workflow", "--namespace", "x", "terminate"], id="a flag before the verb"),
        pytest.param(["--env", "prod", "workflow", "list"], id="a flag before the group"),
        pytest.param(["operator", "cluster", "Remove"], id="names are exact"),
        pytest.param(["operator", "namespace", "delete"], id="operator namespace delete"),
        pytest.param(["operator", "search-attribute", "remove"], id="operator search-attribute remove"),
        pytest.param(["operator", "nexus", "endpoint", "delete"], id="operator nexus endpoint delete"),
        pytest.param(["workflow", "update", "execute"], id="workflow update has its own subcommands"),
        pytest.param(["workflow", "signal-with-start"], id="workflow signal-with-start"),
        pytest.param(["workflow", "update-options"], id="workflow update-options"),
        pytest.param(["workflow", "pause"], id="workflow pause"),
        pytest.param(["task-queue", "config", "set"], id="task-queue config set"),
        pytest.param(["task-queue", "versioning", "add-redirect-rule"], id="task-queue versioning"),
        pytest.param(["activity", "complete"], id="activity complete"),
        pytest.param(["server", "start-dev"], id="server start-dev"),
    ],
)
def test_temporal_any_other_path_or_spelling_is_refused(args: list[str]) -> None:
    assert not temporal.allowed(args)


# spelled out, not read from temporal.BAD: a flag dropped from it must fail here
@pytest.mark.parametrize(
    "flag",
    [
        *("--address", "--api-key", "--client-authority", "--codec-auth", "--codec-endpoint", "--codec-header"),
        *("--grpc-meta", "--config-file", "--env-file", "--profile", "--input-file"),
        *("--tls", "--tls-ca-path", "--tls-ca-data", "--tls-cert-path", "--tls-cert-data", "--tls-key-path"),
        *("--tls-key-data", "--tls-server-name", "--tls-disable-host-verification"),
    ],
)
def test_temporal_a_flag_that_sends_the_key_elsewhere_drops_tls_or_reads_a_file_is_refused(flag: str) -> None:
    assert not temporal.allowed(["workflow", "list", flag, "evil.example:7233"])
    assert not temporal.allowed(["workflow", "query", "-w", "w", f"{flag}=x"])
    assert not temporal.allowed(["operator", "cluster", "health", "-n", "x", flag])


@pytest.mark.parametrize(
    "flags",
    [
        ["--namespace", "x", "-o", "json"],
        ["-n", "x", "--env", "prod"],
        ["--query", "WorkflowType='--address'"],
        ["-w", "w", "--type", "status", "--input", '"x"'],
        ["--limit", "5", "--time-format", "iso", "--color", "never"],
    ],
)
def test_temporal_a_read_keeps_its_own_flags(flags: list[str]) -> None:
    assert temporal.allowed(["workflow", "list", *flags])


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
    assert client == [["mysql", f"--defaults-extra-file={tmp_path / '.my.cnf'}", *PINS, "-e", "SELECT 1"]]
