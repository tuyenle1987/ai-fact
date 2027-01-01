"""Read-only Postgres connector (ships with ai-fact — portable, no deps).

Runs ONE read query via `psql` and prints the result. Refuses anything that isn't a
read. Connection comes from ~/.pgpass or the PGHOST/PGUSER/PGDATABASE env vars (or a
$PG_DSN connection string) — never from this app. Use a READ-ONLY role.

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
    r"REVOKE|CALL|COPY|LOCK|SET|VACUUM|REINDEX|CLUSTER|BEGIN|COMMIT|DO)\b",
    re.I,
)


def is_read_only(sql: str) -> bool:
    bare = re.sub(r"'(?:[^'\\]|\\.)*'|\"[^\"]*\"|--[^\n]*|/\*.*?\*/", " ", sql, flags=re.S)
    if ";" in bare.strip().rstrip(";"):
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
    argv = ["psql", "-X", "-A", "-P", "pager=off"]
    if os.environ.get("PG_DSN"):
        argv += [os.environ["PG_DSN"]]
    argv += ["-c", sql]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    except FileNotFoundError:
        sys.exit("psql not found — install it (see this file's header).")
    sys.stdout.write(r.stdout)
    if r.returncode:
        sys.stderr.write(r.stderr)
    sys.exit(r.returncode)
