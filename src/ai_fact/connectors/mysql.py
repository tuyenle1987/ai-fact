"""Read-only MySQL connector (ships with ai-fact — portable, no deps).

Runs ONE read query via the `mysql` client and prints the result. Refuses anything
that isn't a read. The DB login comes from ~/.my.cnf (or $MYSQL_CNF) — never from
this app, so no password is typed or stored here. Use a READ-ONLY database user.

  ai-fact connector mysql "SELECT id, status FROM orders ORDER BY id DESC LIMIT 20"

Setup: `brew install mysql-client` (macOS) or `apt install default-mysql-client`;
put a [client] block (host/user/password of a read-only user) in ~/.my.cnf, chmod 600.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

READ_OK = re.compile(r"^\s*(SELECT|SHOW|DESCRIBE|DESC|EXPLAIN|WITH)\b", re.I)
WRITE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|REPLACE|MERGE|DROP|TRUNCATE|CREATE|ALTER|RENAME|"
    r"GRANT|REVOKE|CALL|LOAD|SET|USE|LOCK|UNLOCK|HANDLER|START|COMMIT|OUTFILE|DUMPFILE)\b",
    re.I,
)


def is_read_only(sql: str) -> bool:
    """True only if sql is a single read statement. Strips strings/comments first so a
    word like 'update' inside a literal can't trip it, and a write keyword can't hide."""
    bare = re.sub(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`|--[^\n]*|#[^\n]*|/\*.*?\*/", " ", sql, flags=re.S)
    if ";" in bare.strip().rstrip(";"):
        return False  # more than one statement
    return bool(READ_OK.match(bare)) and not WRITE.search(bare)


def main(argv: list[str] | None = None) -> None:
    a = sys.argv[1:] if argv is None else argv
    if a[:1] == ["--selfcheck"]:
        assert is_read_only("SELECT * FROM t WHERE note='please update now' LIMIT 1")
        assert is_read_only("  with x as (select 1) select * from x")
        assert not is_read_only("UPDATE t SET x=1")
        assert not is_read_only("SELECT 1; DROP TABLE t")
        assert not is_read_only("SELECT * FROM t INTO OUTFILE '/tmp/x'")
        print("selfcheck OK")
        return
    sql = " ".join(a).strip()
    if not sql:
        sys.exit('usage: ai-fact connector mysql "SELECT ..."')
    if not is_read_only(sql):
        sys.exit("refused: read-only connector (one SELECT/SHOW/DESCRIBE/EXPLAIN statement only)")
    cnf = os.path.expanduser(os.environ.get("MYSQL_CNF", "~/.my.cnf"))
    argv = ["mysql"]
    if Path(cnf).exists():
        argv.append(f"--defaults-extra-file={cnf}")
    argv += ["--batch", "-e", sql]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    except FileNotFoundError:
        sys.exit("mysql client not found — install it (see this file's header).")
    sys.stdout.write(r.stdout)
    if r.returncode:
        sys.stderr.write(r.stderr)
    sys.exit(r.returncode)
