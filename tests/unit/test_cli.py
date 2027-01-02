"""cli.py: each command hands its arguments to its module untouched; serve and setup take typed options."""

from typing import Any

import pytest
from typer.testing import CliRunner

from ai_fact import cli
from tests.conftest import Sandbox

runner = CliRunner()


@pytest.fixture
def got(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Each module's main records the argv it was handed."""
    seen: dict[str, Any] = {}
    for name, mod in [
        ("run", cli.runner),
        ("orchestrate", cli.orchestrator),
        ("playbooks", cli.playbooks),
        ("memory", cli.memory),
        ("knowledge", cli.knowledge),
        ("progress", cli.progress),
        ("board", cli.board),
    ]:
        monkeypatch.setattr(mod, "main", lambda argv, name=name: seen.__setitem__(name, argv))
    for c in cli.Connector:
        monkeypatch.setitem(cli.CONNECTORS, c, lambda argv, c=c: seen.__setitem__(f"connector {c}", argv))
    return seen


@pytest.mark.parametrize(
    "args",
    [
        ["run", "watch-prs"],
        ["run", "fix-bugs", "PROJ-1"],
        ["orchestrate", "fix-bugs", "PROJ-1"],
        ["playbooks", "discover"],
        ["playbooks", "read", "deploy-check"],
        ["playbooks", "read", "ship", "PROJ-8", "2", "deploy-check"],
        ["playbooks", "search", "roll", "out", "--help"],
        ["memory", "recall", "dev", "what", "-k", "3", "--since-days", "1"],
        ["memory", "recall", "dev", "--help"],
        ["knowledge", "add", "a fact", "--space", "s", "--topic", "t", "--source", "x", "--ref", "u", "--tags", "z"],
        ["knowledge", "search", "q", "-k", "2", "--since-days", "7", "--space", "s"],
        ["progress", "fix-bugs", "PROJ-1", "-1", "dev", "running"],
        ["board", "post", "w", "PROJ-8", "1", "--", "x"],
        # a leading `--` is the module's to read, as it was the old script's: Click alone would drop it
        *[
            [name, "--", "x"]
            for name in ("run", "orchestrate", "playbooks", "memory", "knowledge", "progress", "board")
        ],
        ["memory", "--"],
        ["progress", "--", "w", "PROJ-1"],
        ["run", "w", "--", "PROJ-1"],
    ],
)
def test_arguments_pass_through_untouched(args: list[str], got: dict[str, Any]) -> None:
    r = runner.invoke(cli.app, args)
    assert r.exit_code == 0, r.output
    assert got == {args[0]: args[1:]}


@pytest.mark.parametrize(
    "args",
    [
        ["github", "gh", "pr", "list", "--json", "title,url", "-R", "owner/repo", "--state", "open"],
        ["github", "git", "-C", "/repo", "log", "--oneline", "-20"],
        ["github", "gh", "pr", "view", "1", "--help"],
        ["github", "--selfcheck"],
        ["mysql", "SELECT 1", "--batch"],
        ["postgres", "SELECT -1"],
        ["temporal", "workflow", "list", "--query", "x=1", "-o", "json"],
        ["github", "--", "gh", "pr", "list"],
    ],
)
def test_connector_flags_reach_the_connector_verbatim(args: list[str], got: dict[str, Any]) -> None:
    r = runner.invoke(cli.app, ["connector", *args])
    assert r.exit_code == 0, r.output
    assert got == {f"connector {args[0]}": args[1:]}


def test_an_unknown_connector_is_refused(got: dict[str, Any]) -> None:
    r = runner.invoke(cli.app, ["connector", "slack", "post"])
    assert r.exit_code == 2
    assert not got


def test_help_lists_every_command_but_the_internal_one() -> None:
    r = runner.invoke(cli.app, ["--help"])
    assert r.exit_code == 0
    for name in ("run", "playbooks", "memory", "knowledge", "progress", "board", "connector", "setup", "serve"):
        assert f"  {name} " in r.output
    assert "orchestrate" not in r.output


def test_serve_starts_the_server_on_the_port_and_opens_the_page(monkeypatch: pytest.MonkeyPatch) -> None:
    from ai_fact.api import app as server

    calls: list[tuple[int, bool]] = []
    monkeypatch.setattr(server, "serve", lambda port, open_page: calls.append((port, open_page)))
    assert runner.invoke(cli.app, ["serve"]).exit_code == 0
    assert runner.invoke(cli.app, ["serve", "--port", "9999", "--open"]).exit_code == 0
    monkeypatch.setenv("PORT", "8800")
    assert runner.invoke(cli.app, ["serve"]).exit_code == 0
    assert calls == [(8787, False), (9999, True), (8800, False)]


def test_serve_on_a_busy_port_says_so_and_exits_1(monkeypatch: pytest.MonkeyPatch) -> None:
    from ai_fact.api import app as server

    def busy(port: int, open_page: bool) -> None:
        raise server.PortInUse(port)

    monkeypatch.setattr(server, "serve", busy)
    r = runner.invoke(cli.app, ["serve", "--port", "9999", "--open"])
    assert (r.exit_code, r.stdout) == (1, "")
    assert r.stderr == f"error: {server.PortInUse(9999)}\n"
    assert r.stderr.startswith("error: port 9999 is already in use")


def test_setup_seeds_config_once_and_makes_the_folders(sandbox: Sandbox) -> None:
    r = runner.invoke(cli.app, ["setup"])
    assert r.exit_code == 0, r.output
    cfg = sandbox.data / "config.json"
    assert cfg.read_text() == cli.paths.seed_file().read_text()
    assert "Seeded" in r.output
    assert "from seed.json (6 playbooks, 5 agents, 5 workflows)." in r.output
    for d in (sandbox.home / ".claude" / "skills", sandbox.home / ".claude" / "agents"):
        assert d.is_dir()
    assert (sandbox.data / "runs").is_dir()
    assert (sandbox.data / "logs").is_dir()
    assert "WARNING" not in r.output  # the sandbox's fake claude is found
    cfg.write_text('{"mine": true}')
    again = runner.invoke(cli.app, ["setup", "--vector"])
    assert again.exit_code == 0
    assert "Seeded" not in again.output
    assert "ai-fact[vector]" in again.output
    assert cfg.read_text() == '{"mine": true}'


def test_setup_vector_says_whether_an_embedder_is_there_and_never_installs_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    looked: list[str] = []
    monkeypatch.setattr(cli.importlib.util, "find_spec", lambda name: looked.append(name) or name == "fastembed")
    r = runner.invoke(cli.app, ["setup", "--vector"])
    assert (r.exit_code, looked) == (0, ["model2vec", "fastembed"])
    assert "Checking local vector memory (embedder)…\nVector memory ready.\n" in r.output
    monkeypatch.setattr(cli.importlib.util, "find_spec", lambda name: None)
    r = runner.invoke(cli.app, ["setup", "--vector"])
    assert "No embedder installed — memory stays on recency/keyword." in r.output
    assert "uv tool install 'ai-fact[vector]'" in r.output


MISSING = (
    "WARNING: Claude Code CLI 'claude' not found.\n"
    "         On macOS and Linux the advisor in the page installs it: start ai-fact serve --open, then\n"
    "         the advisor next to the Main Hall takes it from there.\n"
    "         Elsewhere: https://code.claude.com/docs/en/setup\n"
)


def test_setup_warns_when_claude_is_missing_and_says_the_advisor_installs_it(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AI_FACT_CLAUDE", str(sandbox.home / "nope"))
    r = runner.invoke(cli.app, ["setup"])
    assert r.exit_code == 0
    assert r.output.startswith(MISSING)


GH_USAGE = (
    "usage: ai-fact connector github gh <read-verb> ...  |  ai-fact connector github git -C <dir> <read-verb> ..."
)
PB_USAGE = "usage: ai-fact playbooks discover | prune | search <words...> | read [<factory> <KEY or -> <step>] <slug>\n"


@pytest.mark.parametrize(
    ("args", "code", "said"),
    [
        (["run"], 2, "usage: ai-fact run <slug> [TICKET_KEY]\n"),
        (["orchestrate"], 2, "usage: ai-fact orchestrate <slug> [KEY]\n"),
        (["playbooks"], 1, PB_USAGE),
        (["playbooks", "mine"], 1, PB_USAGE),
        (["progress", "w", "PROJ-1"], 2, "usage: ai-fact progress <slug> <key> <step> [who] [status]\n"),
        (["memory", "remember", "dev"], 2, "nothing to remember\n"),
        (["knowledge", "drop"], 2, "unknown command: drop\n"),
        (["board", "post", "w", "-", "one", "x"], 2, "step must be a number\n"),
        (["connector", "github"], 1, GH_USAGE + "\n"),
        (["connector", "github", "--selfcheck"], 0, "selfcheck OK\n"),
        (
            ["connector", "mysql", "DROP TABLE t"],
            1,
            "refused: read-only connector (one SELECT/SHOW/DESCRIBE/EXPLAIN statement only)\n",
        ),
        (["connector", "postgres"], 1, 'usage: ai-fact connector postgres "SELECT ..."\n'),
    ],
)
def test_each_command_keeps_its_modules_output_and_exit_code(args: list[str], code: int, said: str) -> None:
    r = runner.invoke(cli.app, args)
    assert (r.exit_code, r.output) == (code, said)


def test_the_usage_of_memory_and_knowledge(sandbox: Sandbox) -> None:
    assert runner.invoke(cli.app, ["memory"]).output == cli.memory.USAGE + "\n"
    assert runner.invoke(cli.app, ["knowledge"]).output == f"{cli.knowledge.__doc__}\n"


def test_a_flag_after_a_command_is_the_modules_to_read(sandbox: Sandbox) -> None:
    r = runner.invoke(cli.app, ["memory", "remember", "dev", "--help"])
    assert r.exit_code == 0
    assert '"agent": "dev"' in r.output
    assert cli.memory.recall("dev")["results"][0]["text"] == "--help", "Typer kept --help for itself"


def test_no_command_or_no_connector_name_shows_help(got: dict[str, Any]) -> None:
    bare = runner.invoke(cli.app, [])
    assert bare.exit_code == 2
    assert "Commands:" in bare.output
    r = runner.invoke(cli.app, ["connector"])
    assert r.exit_code == 2
    assert "Missing argument 'name'" in r.output
    assert not got
