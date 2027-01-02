"""The commands agents call keep their arguments, output and exit codes (the old scripts', renamed to ai-fact)."""

import json
import re
import subprocess
import sys

import pytest

from ai_fact import paths
from tests.conftest import Sandbox, script
from tests.integration.helpers import ai_fact


@pytest.fixture
def tools(sandbox: Sandbox) -> None:
    """gh, git, mysql, psql and temporal fakes that print how the connector called them."""
    for t in ("gh", "git", "mysql", "psql", "temporal"):
        script(sandbox.bin / t, f'echo "{t} $*"')


REFUSED_GH = (
    "refused: read-only connector (gh pr/issue/repo/run/search view/list, or git log/show/diff/status/... only)\n"
)


@pytest.mark.parametrize(
    ("args", "rc", "out", "err"),
    [
        (["run"], 2, "usage: ai-fact run <slug> [TICKET_KEY]\n", ""),
        (["orchestrate"], 2, "usage: ai-fact orchestrate <slug> [KEY]\n", ""),
        (["progress", "a", "b"], 2, "", "usage: ai-fact progress <slug> <key> <step> [who] [status]\n"),
        (["playbooks"], 1, "", "usage: ai-fact playbooks discover | prune | read <slug>\n"),
        (["playbooks", "bogus"], 1, "", "usage: ai-fact playbooks discover | prune | read <slug>\n"),
        (["playbooks", "read"], 1, "", "usage: ai-fact playbooks discover | prune | read <slug>\n"),
        (["memory", "--help"], 2, "", "need an agent name\n"),  # --help reaches the module, as it did
        (
            ["connector", "github"],
            1,
            "",
            "usage: ai-fact connector github gh <read-verb> ...  |  ai-fact connector github git -C <dir> <read-verb> ...\n",
        ),
        (["connector", "github", "--selfcheck"], 0, "selfcheck OK\n", ""),
        (["connector", "github", "svn", "log"], 1, "", "refused: first arg must be 'gh' or 'git'\n"),
        (["connector", "github", "gh", "pr", "merge", "1"], 1, "", REFUSED_GH),
        (
            ["connector", "github", "gh", "pr", "list", "--json", "title", "-R", "o/r"],
            0,
            "gh pr list --json title -R o/r\n",
            "",
        ),
        (["connector", "github", "git", "push"], 1, "", REFUSED_GH),
        (["connector", "mysql"], 1, "", 'usage: ai-fact connector mysql "SELECT ..."\n'),
        (
            ["connector", "mysql", "DELETE FROM t"],
            1,
            "",
            "refused: read-only connector (one SELECT/SHOW/DESCRIBE/EXPLAIN statement only)\n",
        ),
        (["connector", "postgres"], 1, "", 'usage: ai-fact connector postgres "SELECT ..."\n'),
        (
            ["connector", "postgres", "SELECT 1"],
            0,
            "psql -X -A -q -P pager=off -c SET default_transaction_read_only = on -c SELECT 1\n",
            "",
        ),
        (["connector", "temporal", "workflow", "list", "-o", "json"], 0, "temporal workflow list -o json\n", ""),
        (
            ["connector", "temporal", "workflow", "terminate", "-w", "x"],
            1,
            "",
            "refused: read-only connector (temporal <workflow|schedule|...> <list|describe|show|count|query> only)\n",
        ),
    ],
)
@pytest.mark.usefixtures("tools")
def test_old_commands_keep_their_output_and_exit_codes(args: list[str], rc: int, out: str, err: str) -> None:
    r = ai_fact(*args)
    assert (r.returncode, r.stdout, r.stderr) == (rc, out, err)


@pytest.mark.usefixtures("tools")
def test_a_git_read_reaches_git_with_the_switches_that_turn_off_the_repos_commands(sandbox: Sandbox) -> None:
    repo = sandbox.home / "r"  # a git dir as the gate's own checks see one, before any git runs
    for d in ("objects", "refs"):
        (repo / ".git" / d).mkdir(parents=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    found = f"{repo.resolve()}/.git\n.git\n{repo.resolve()}\n"  # what rev-parse prints there
    script(
        sandbox.bin / "git",
        f'case "$*" in *" rev-parse --absolute-git-dir "*) printf "{found}";; *) echo "git $*";; esac',
    )
    r = ai_fact("connector", "github", "git", "-C", str(repo), "log", "--oneline")
    assert (r.returncode, r.stderr) == (0, "")
    assert r.stdout == (
        "git --no-pager --no-optional-locks -c core.fsmonitor=false -c core.hooksPath=/dev/null"
        " -c safe.bareRepository=explicit -c grep.fallbackToNoIndex=false -c gpg.program=gpg"
        " -c gpg.ssh.program=ssh-keygen -c gpg.x509.program=gpgsm -c log.showSignature=false"
        " -c diff.submodule=short -c status.submoduleSummary=false -c submodule.recurse=false"
        f" -C {repo} log --no-textconv --oneline\n"
    )


@pytest.mark.usefixtures("tools")
def test_mysql_reads_its_login_from_the_cnf_file(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    cnf = sandbox.home / "my.cnf"
    cnf.write_text("[client]\n")
    monkeypatch.setenv("MYSQL_CNF", str(cnf))
    r = ai_fact("connector", "mysql", "SELECT 1")
    pins = "--default-character-set=utf8mb4 --skip-named-commands --init-command=SET SESSION TRANSACTION READ ONLY"
    assert (r.returncode, r.stdout) == (0, f"mysql --defaults-extra-file={cnf} {pins} --batch -e SELECT 1\n")


def test_an_unknown_connector_is_a_usage_error() -> None:
    r = ai_fact("connector", "nope")
    assert r.returncode == 2
    assert "'nope' is not one of 'github', 'mysql', 'postgres', 'temporal'" in r.stderr


@pytest.mark.parametrize(
    "args", [["--help"], ["run"], ["progress", "a"], ["connector", "github", "--selfcheck"], ["connector", "nope"]]
)
def test_python_dash_m_ai_fact_is_the_same_command(args: list[str]) -> None:
    a = ai_fact(*args)
    m = subprocess.run([sys.executable, "-m", "ai_fact", *args], capture_output=True, text=True, check=False)
    assert (a.returncode, a.stdout, a.stderr) == (m.returncode, m.stdout, m.stderr)


STAMP = r"\[\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[-+]\d\d:\d\d\]"


def test_memory_and_knowledge_live_in_the_data_dir(sandbox: Sandbox) -> None:
    r = ai_fact("memory", "remember", "dev", "fixed", "the", "null", "check")
    assert (r.returncode, r.stdout) == (0, '{"agent": "dev", "kind": "note", "semantic": false}\n')
    r = ai_fact("memory", "recall", "dev", "null")
    assert re.fullmatch(rf"# dev memory \(recency/keyword\):\n{STAMP} <note> fixed the null check\n", r.stdout)
    r = ai_fact("knowledge", "add", "orders ship west", "--space", "ops", "--topic", "shipping")
    assert (r.returncode, r.stdout) == (0, '{"agent": "__system__", "kind": "index", "semantic": false}\n')
    assert re.fullmatch(
        rf"# system index \(recency/keyword\):\n{STAMP} orders ship west\n",
        ai_fact("knowledge", "search", "orders").stdout,
    )
    assert ai_fact("knowledge", "tree").stdout == "ops  (1)\n  └─ shipping  (1)\n"
    assert ai_fact("memory", "status").stdout.startswith(f"memory db: {sandbox.data / 'index.db'}\n")
    assert (sandbox.data / "index.db").is_file()


def test_progress_lands_in_the_data_dir(sandbox: Sandbox) -> None:
    r = ai_fact("progress", "w", "PROJ-1", "2", "dev", "running")
    row = json.loads(r.stdout)
    assert r.returncode == 0
    assert row.pop("at")
    assert row == {"slug": "w", "key": "PROJ-1", "step": 2, "who": "dev", "status": "running"}
    saved = json.loads((sandbox.data / "runs" / "progress.jsonl").read_text())
    assert saved.pop("at")
    assert saved == row


def test_setup_on_an_empty_data_dir(sandbox: Sandbox) -> None:
    assert not sandbox.data.exists()
    r = ai_fact("setup")
    assert r.returncode == 0, r.stderr
    assert (sandbox.data / "config.json").read_bytes() == paths.seed_file().read_bytes()
    seed = json.loads((sandbox.data / "config.json").read_text())
    assert (len(seed["playbooks"]), len(seed["agents"]), len(seed["workflows"])) == (6, 5, 5)
    assert r.stdout == (
        f"Seeded {sandbox.data / 'config.json'} from seed.json (6 playbooks, 5 agents, 5 workflows).\n"
        "Done. Start it with:  ai-fact serve --open\n"
        "Agent memory is on (recency/keyword). For semantic recall: ai-fact setup --vector\n"
    )
    made = (sandbox.data / "runs", sandbox.data / "logs", sandbox.home / ".claude" / "skills")
    assert all(d.is_dir() for d in (*made, sandbox.home / ".claude" / "agents"))
    assert sorted(p.name for p in sandbox.data.iterdir()) == ["config.json", "logs", "runs"]
    (sandbox.data / "config.json").write_text('{"mine": true}')
    again = ai_fact("setup", "--vector")
    assert again.returncode == 0
    assert "Seeded" not in again.stdout
    assert "ai-fact[vector]" in again.stdout
    assert (sandbox.data / "config.json").read_text() == '{"mine": true}', "a re-run kept the config"


def test_setup_with_no_claude_still_sets_up_and_says_why_runs_will_not_work(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AI_FACT_CLAUDE", str(sandbox.home / "no-claude"))
    r = ai_fact("setup")
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith(
        "WARNING: Claude Code CLI 'claude' not found.\n"
        "         On macOS and Linux the advisor in the page installs it: start ai-fact serve --open, then\n"
        "         the advisor next to the Main Hall takes it from there.\n"
        "         Elsewhere: https://code.claude.com/docs/en/setup\n"
    )
    assert (sandbox.data / "config.json").is_file()
