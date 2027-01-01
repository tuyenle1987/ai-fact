"""Read-only Postgres connector (ships with ai-fact — portable, no deps).

Runs ONE read query via `psql` and prints the result. Refuses anything that isn't a
read. Connection comes from ~/.pgpass or the PGHOST/PGUSER/PGDATABASE env vars (or a
$PG_DSN connection string) — never from this app. Use a READ-ONLY role: the gate reads
SQL text, and a function call (dblink_exec(), pg_terminate_backend(), lo_export())
passes it, so only the role's grants decide what it may do.

  ai-fact connector postgres "SELECT id, status FROM schedules ORDER BY id DESC LIMIT 20"

Setup: `brew install libpq` (macOS) or `apt install postgresql-client`; create a
read-only role and put its login in ~/.pgpass (chmod 600) or the PG* env vars.
"""

import os
import re
import subprocess
import sys

READ_OK = re.compile(r"^\s*(SELECT|SHOW|DESCRIBE|EXPLAIN|WITH|TABLE|VALUES)\b", re.I)
WRITE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|MERGE|DROP|TRUNCATE|CREATE|ALTER|RENAME|GRANT|"
    r"REVOKE|CALL|COPY|LOCK|SET|VACUUM|REINDEX|CLUSTER|BEGIN|COMMIT|DO|INTO)\b",  # SELECT ... INTO makes a table
    re.I,
)
# The server's lexer. A \ in '...' is refused: it escapes there too when standard_conforming_strings is off (an old
# server, a database or role default, PG_DSN's options), and the gate cannot see that. An E'...' holds ASCII only:
# under a BIG5, GBK or SJIS client encoding a byte above 0x7f can take the \ after it into its character.
START = "A-Za-z_\x80-\U0010ffff"  # what starts a name or a $tag$
WORD = re.compile(f"[{START}][{START}0-9$]*")  # read whole, so a $ inside a name opens no dollar quote
DOLLAR = re.compile(f"\\$(?:[{START}][{START}0-9]*)?\\$")  # $tag$ or $$; $1 is a parameter
LITERAL = re.compile(rf"--[^\n\r]*|'(?:[^'\\]|'')*+'|\"(?:[^\"]|\"\")*+\"|({DOLLAR.pattern})(?s:.*?)\1")
ESCAPED = re.compile(r"'(?:[^'\\]|\\.|'')*+'", re.S)  # after E
BITS = re.compile(r"'[^']*+'")  # after B or X: '' ends it and opens another string
# A quote after a newline continues the literal in its own mode. Refused after any space, to be sure.
CONTINUED = re.compile(r"(?:\s|--[^\n\r]*)*+'")
NESTED = re.compile(r"/\*|\*/")
READ_ONLY = "SET default_transaction_read_only = on"


def comment_end(sql: str, i: int) -> int | None:
    """Index just past the */ that closes the /* at i: they nest."""
    depth = 0
    for m in NESTED.finditer(sql, i):
        depth += 1 if m.group() == "/*" else -1
        if not depth:
            return m.end()
    return None


def code_only(sql: str) -> str | None:
    """sql with each string, quoted name and comment blanked, cut where the server cuts it; None when unsure."""
    out: list[str] = []
    i = 0
    while i < len(sql):
        if sql.startswith("/*", i):
            end = comment_end(sql, i)
        elif sql[i] in "eEbBxX" and sql.startswith("'", i + 1):  # a name is read whole, so this starts a token
            m = (ESCAPED if sql[i] in "eE" else BITS).match(sql, i + 1)
            end = m.end() if m and m.group().isascii() and not CONTINUED.match(sql, m.end()) else None
        elif m := LITERAL.match(sql, i):
            end = m.end()
        elif sql[i] in "'\"" or DOLLAR.match(sql, i):
            end = None  # a quote that never ends
        else:
            token = w.group() if (w := WORD.match(sql, i)) else sql[i]
            out.append(token)
            i += len(token)
            continue
        if end is None:
            return None
        out.append(" ")
        i = end
    return "".join(out)


def is_read_only(sql: str) -> bool:
    bare = code_only(sql)
    if bare is None or ";" in bare.strip().rstrip(";"):
        return False
    return bool(READ_OK.match(bare)) and not WRITE.search(bare)


def main(argv: list[str] | None = None) -> None:
    a = sys.argv[1:] if argv is None else argv
    if a[:1] == ["--selfcheck"]:
        assert is_read_only("SELECT * FROM t WHERE note='copy this' LIMIT 1")
        assert not is_read_only("COPY t TO '/tmp/x'")
        assert not is_read_only("DELETE FROM t")
        assert not is_read_only("SELECT 1; DROP TABLE t")
        print("selfcheck OK")
        return
    sql = " ".join(a).strip()
    if not sql:
        sys.exit('usage: ai-fact connector postgres "SELECT ..."')
    if not is_read_only(sql):
        sys.exit("refused: read-only connector (one SELECT/WITH/EXPLAIN statement only)")
    # Read-only by a SET of its own once connected, so the server refuses a table write the gate missed. Not by
    # PGOPTIONS: a PG_DSN with its own options= replaces those. -q keeps the SET's reply out of the output.
    argv = ["psql", "-X", "-A", "-q", "-P", "pager=off"]
    if os.environ.get("PG_DSN"):
        argv += [os.environ["PG_DSN"]]
    argv += ["-c", READ_ONLY, "-c", sql]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    except FileNotFoundError:
        sys.exit("psql not found — install it (see this file's header).")
    sys.stdout.write(r.stdout)
    if r.returncode:
        sys.stderr.write(r.stderr)
    sys.exit(r.returncode)
