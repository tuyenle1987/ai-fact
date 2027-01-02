"""The `ai-fact` command: one console script for the server, the runs, and the tools agents call.

The commands agents and launchd call (run, orchestrate, playbooks, memory, knowledge, progress,
connector) keep their old arguments, output and exit codes: Typer hands their arguments over
untouched and the module parses them as it always did.
"""

import importlib.util
import json
import shutil
import sys
from enum import StrEnum
from typing import Annotated, Any

import typer
import typer.core

from ai_fact import board, knowledge, memory, orchestrator, paths, playbooks, progress, runner
from ai_fact.connectors import github, mysql, postgres, temporal

app = typer.Typer(
    name="ai-fact",
    help="Turn Claude Code into scheduled watchers, agents and workflows.",
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode=None,  # help texts hold literal [brackets]
    pretty_exceptions_enable=False,  # a crash prints the plain traceback the old scripts printed
)

# Typer must not parse these: every argument after the command, even --help, goes to the module as-is.
PASS_THROUGH: dict[str, Any] = {
    "allow_extra_args": True,
    "ignore_unknown_options": True,
    "allow_interspersed_args": False,
    "help_option_names": [],
}


class RawArgs(typer.core.TyperCommand):
    """Hands the module every argument as typed. Click drops a leading `--`, which the old scripts saw:
    `memory -- status` was "unknown command: --" and `progress -- w PROJ-1` reported slug '--'."""

    def parse_args(self, ctx: Any, args: list[str]) -> list[str]:  # Any: Typer's Context is its vendored Click's
        raw = list(args)  # Click consumes the list it parses
        super().parse_args(ctx, args)
        ctx.args = raw
        return raw


@app.command(cls=RawArgs, context_settings=PASS_THROUGH)
def run(ctx: typer.Context) -> None:
    """Run one installed watcher or workflow now: run <slug> [TICKET_KEY]. launchd calls this."""
    runner.main(ctx.args)


@app.command(cls=RawArgs, context_settings=PASS_THROUGH, hidden=True)
def orchestrate(ctx: typer.Context) -> None:
    """Run a workflow as a team, one claude session per step: orchestrate <slug> [KEY]."""
    orchestrator.main(ctx.args)


@app.command("playbooks", cls=RawArgs, context_settings=PASS_THROUGH)
def playbooks_job(ctx: typer.Context) -> None:
    """Grow playbooks from real work, or find and read one: playbooks discover | prune | search <words> | read <slug>."""
    playbooks.main(ctx.args)


@app.command("memory", cls=RawArgs, context_settings=PASS_THROUGH)
def memory_cmd(ctx: typer.Context) -> None:
    """Per-agent memory: remember, recall, status."""
    memory.main(ctx.args)


@app.command("knowledge", cls=RawArgs, context_settings=PASS_THROUGH)
def knowledge_cmd(ctx: typer.Context) -> None:
    """The system-wide index: add, search, tree, status."""
    knowledge.main(ctx.args)


@app.command("progress", cls=RawArgs, context_settings=PASS_THROUGH)
def progress_cmd(ctx: typer.Context) -> None:
    """Report a workflow step to the 3D factory: progress <slug> <key> <step> [who] [status]."""
    progress.main(ctx.args)


@app.command("board", cls=RawArgs, context_settings=PASS_THROUGH)
def board_cmd(ctx: typer.Context) -> None:
    """A task's board: board post <slug> <KEY or -> <step> <text...> | board show <slug> <KEY or ->."""
    board.main(ctx.args)


class Connector(StrEnum):
    github = "github"
    mysql = "mysql"
    postgres = "postgres"
    temporal = "temporal"


CONNECTORS = {
    Connector.github: github.main,
    Connector.mysql: mysql.main,
    Connector.postgres: postgres.main,
    Connector.temporal: temporal.main,
}


@app.command(context_settings={**PASS_THROUGH, "help_option_names": ["--help"]})  # the args after NAME pass through
def connector(
    ctx: typer.Context, name: Annotated[Connector, typer.Argument(help="Which read-only connector.")]
) -> None:
    """A read-only connector: connector <github|mysql|postgres|temporal> <arguments...>."""
    CONNECTORS[name](ctx.args)


@app.command()
def setup(
    vector: Annotated[bool, typer.Option("--vector", help="How to turn on semantic agent memory.")] = False,
) -> None:
    """Make the data dir and seed config.json from the starter examples. Safe to re-run."""
    if not shutil.which(paths.claude_bin()):
        print("WARNING: Claude Code CLI 'claude' not found.")
        print("         On macOS and Linux the advisor in the page installs it: start ai-fact serve --open, then")
        print("         the advisor next to the Main Hall takes it from there.")
        print("         Elsewhere: https://code.claude.com/docs/en/setup")
    for d in (paths.skills_dir(), paths.agents_dir(), paths.runs_dir(), paths.logs_dir()):
        d.mkdir(parents=True, exist_ok=True)
    cfg = paths.config_file()
    if not cfg.exists():
        seed = json.loads(paths.seed_file().read_text())
        shutil.copyfile(paths.seed_file(), cfg)
        counts = f"{len(seed['playbooks'])} playbooks, {len(seed['agents'])} agents, {len(seed['workflows'])} workflows"
        print(f"Seeded {cfg} from seed.json ({counts}).")
    if vector:
        # ponytail: checks, never installs: the code folder holds only code, and the tool that installed
        # ai-fact (uv, pipx, pip) owns its environment. These are the embedders memory.get_embedder tries.
        print("Checking local vector memory (embedder)…")
        if any(importlib.util.find_spec(m) for m in ("model2vec", "fastembed", "sentence_transformers")):
            print("Vector memory ready.")
        else:
            print("No embedder installed — memory stays on recency/keyword. To add one, install ai-fact with")
            print("the vector extra, e.g. `uv tool install 'ai-fact[vector]'` or `pip install 'ai-fact[vector]'`.")
    print("Done. Start it with:  ai-fact serve --open")
    print("Agent memory is on (recency/keyword). For semantic recall: ai-fact setup --vector")


@app.command()
def serve(
    port: Annotated[int, typer.Option(envvar="PORT", help="Port on 127.0.0.1.")] = 8787,
    open_page: Annotated[bool, typer.Option("--open", help="Open the page in a browser.")] = False,
) -> None:
    """Start the local server (127.0.0.1 only) and serve the page."""
    from ai_fact.api import app as server  # FastAPI loads for serve only: the commands agents call stay quick

    try:
        server.serve(port, open_page=open_page)
    except server.PortInUse as e:
        print(f"error: {e}", file=sys.stderr)
        raise typer.Exit(1) from None
