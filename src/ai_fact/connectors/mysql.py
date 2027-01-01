"""Read-only MySQL connector (ships with ai-fact — portable, no deps).

Runs ONE read query via the `mysql` client and prints the result. Refuses anything
that isn't a read. The DB login comes from ~/.my.cnf (or $MYSQL_CNF) — never from
this app, so no password is typed or stored here. Use a READ-ONLY database user: the
gate reads SQL text, and a function call (LOAD_FILE(), a UDF) passes it, so only the
user's grants decide what it may do.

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
# Read by the server and by the mysql client, which splits statements and runs \ commands (\! is a shell) itself.
# A \ is refused anywhere: whether it escapes the next character depends on the quote and on the server's sql_mode
# (NO_BACKSLASH_ESCAPES ends a '...' at it, ANSI_QUOTES makes "..." a name), which the gate cannot see.
QUOTED = re.compile(r"""'(?:[^']|'')*+'|"(?:[^"]|"")*+"|`(?:[^`]|``)*+`""")
# /*! and /*M! run their text, /*+ is a hint the server reads with its own rules: none of them is skipped
COMMENT = re.compile(r"#[^\n]*|--(?=[ \t\n\r\v\f]|\Z)[^\n]*|/\*(?![!+]|[Mm]!)(?s:.*?)\*/")
LINE_START_COMMENT = re.compile(r"\n\s*(#|--)")  # older clients drop such a line, */ and all, inside a /* */
# Under GBK, BIG5 or SJIS a byte above 0x7f can take the next byte into its character, a ` too. The client is
# pinned to utf8mb4 below, but a server that skips the client's character set reads with its own.
SWALLOWED = re.compile(r"[^\x00-\x7f]`")
READ_ONLY = "SET SESSION TRANSACTION READ ONLY"


def code_only(sql: str) -> str | None:
    """sql with each string, quoted name and comment blanked; None when the client and server could cut it apart."""
    if "\\" in sql or SWALLOWED.search(sql):
        return None
    out: list[str] = []
    i = 0
    while i < len(sql):
        if m := QUOTED.match(sql, i) or COMMENT.match(sql, i):
            if m.group().startswith("/*") and LINE_START_COMMENT.search(m.group()):
                return None
            out.append(" ")
            i = m.end()
        elif sql[i] in "'\"`" or sql.startswith(("--", "/*"), i):
            return None  # a quote or /* that never ends, -- with no space after it, /*!, /*+
        else:
            out.append(sql[i])
            i += 1
    return "".join(out)


def is_read_only(sql: str) -> bool:
    """True only if sql is a single read statement. Strings and comments are blanked first, as mysql reads them, so
    a word like 'update' inside a literal can't trip it, and a write keyword can't hide."""
    bare = code_only(sql)
    if bare is None or ";" in bare.strip().rstrip(";"):
        return False  # unsure, or more than one statement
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
        argv.append(f"--defaults-extra-file={cnf}")  # mysql reads it only as the first argument
    # Over any option file: utf8mb4, as the client cuts statements by its character set, and under GBK or BIG5 cuts
    # them where the gate does not; and no named commands, with which a later line starting `source` runs a file of
    # SQL the gate never read, or `tee` writes one. The init command makes the server refuse a table write the gate
    # missed.
    argv += ["--default-character-set=utf8mb4", "--skip-named-commands", f"--init-command={READ_ONLY}", "--batch"]
    argv += ["-e", sql]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    except FileNotFoundError:
        sys.exit("mysql client not found — install it (see this file's header).")
    sys.stdout.write(r.stdout)
    if r.returncode:
        sys.stderr.write(r.stderr)
    sys.exit(r.returncode)
