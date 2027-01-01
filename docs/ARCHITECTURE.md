# Architecture

ai-fact turns Claude Code into scheduled watchers, agents and workflows. The page builds
everything; the Python package writes the files Claude Code reads and runs `claude -p`.

## Layout

```
src/ai_fact/
  cli.py            the `ai-fact` command (Typer)
  __main__.py       `python -m ai_fact`, the same command
  paths.py          the only module that knows where files live
  claude.py         the only module that builds and runs `claude` commands
  api/              the local server (FastAPI): app.py (create_app, serve), schemas.py, routes/<area>.py
  services/         what each API request does, as plain functions the routes call
  runner.py         runs one watcher or workflow (what launchd calls)
  orchestrator.py   runs a workflow as a team, one claude session per step
  playbooks.py      grows playbooks from real work: discover, prune, team meetings
  memory.py         per-agent memory in SQLite, and `ai-fact memory`
  knowledge.py      the system-wide index, `ai-fact knowledge`
  progress.py       `ai-fact progress`: which step a workflow is on
  connectors/       read-only wrappers for gh/git, mysql, psql and temporal
  examples/seed.json  the starter examples `ai-fact setup` copies
  static/           the built page (gitignored, shipped in the wheel)
web/                the page: Vite + TypeScript (strict), three r128 from npm
  index.html        the page's shell; src/main.ts boots it
  src/              api, state, helpers, generators (the files a watcher/agent/workflow becomes),
                    city.ts + factory.ts (the 3D scenes), screens/, popups/ (one per pop-up)
  test/  e2e/       Vitest (jsdom), Playwright against a real `ai-fact serve`
tests/
  conftest.py       the sandbox every test runs in
  fakes/fake_claude.py  the fake `claude` every test uses
  unit/  integration/
.github/            CI (workflows/ci.yml) and Dependabot
Makefile            the CI gates, for running them before a push
```

## The data dir

Everything the app writes lives in `$AI_FACT_HOME`, by default `~/.ai-fact`:

```
config.json               the page's saved state
runs/<slug>.json          a run-spec, written at install
runs/<slug>__<KEY>.state.json   where a stopped workflow picks up again
runs/agent-sessions.json  each agent's claude session id
runs/progress.jsonl       step-by-step progress the 3D factory shows
runs/locks/               one lock per agent: an agent does one step at a time
logs/<slug>[__<KEY>].log  a run's log; logs/<slug>-<stamp>.md its report
playbooks/                what discovery found, drafts, proposals, the archive
index.db                  agent memory and the system index ($AI_FACT_DB overrides it)
runs.jsonl                one line per finished watcher or workflow run
bin/ai-fact               what agents run when a prompt says `ai-fact ...`
```

The code folder holds only code. Claude Code's own folders are resolved from `$HOME` at call
time: skills in `~/.claude/skills`, agents in `~/.claude/agents`, session logs in
`~/.claude/projects`, schedules in `~/Library/LaunchAgents`.

Environment: `AI_FACT_HOME` (the data dir), `AI_FACT_CLAUDE` (the claude binary, else `claude`
on PATH), `AI_FACT_MODEL` (the embedder model), `AI_FACT_DB` (the database file).
`AI_FACT_CONTEXT` is internal: the server passes the page's "Run it on" text to a run.

## The ai-fact command

| Command | What it does |
|---|---|
| `ai-fact serve [--port 8787] [--open]` | the local server, on 127.0.0.1 only |
| `ai-fact setup [--vector]` | makes the folders and seeds `config.json` |
| `ai-fact run <slug> [KEY]` | runs one installed watcher or workflow now |
| `ai-fact orchestrate <slug> [KEY]` | internal: the team run a workflow hands off to |
| `ai-fact playbooks discover\|prune` | the playbook jobs |
| `ai-fact memory ...`, `ai-fact knowledge ...` | what agents call to remember and search |
| `ai-fact progress <slug> <key> <step> [who] [status]` | what agents call to report a step |
| `ai-fact connector <github\|mysql\|postgres\|temporal> ...` | the read-only connectors |

The commands agents and launchd call hand every argument after the command (for `connector`,
after the connector's name), `--help` included, to the module untouched, so their arguments,
output and exit codes are the ones the old scripts had. Tool allowlists name the command:
`Bash(ai-fact memory *)`, `Bash(ai-fact connector github *)`. A generated launchd plist runs
`/bin/zsh -lc "ai-fact run <slug>"`; at install the server replaces that `ai-fact` with the
absolute path of the installed one, since launchd's PATH may not hold it, and puts
`AI_FACT_HOME=<data dir>` in front when the server runs with one set, since launchd's
environment will not have it. A plist from a pre-release version (`~/ai-fact/run.sh <slug>`) is
pinned the same way.

## How a run flows

1. Install (from the page) writes the skill or agent files, the plist, and `runs/<slug>.json`.
2. launchd, or Run now in the page, starts `ai-fact run <slug> [KEY]`. The runner refuses a
   ticket that is already running, then sends its own output to the run's log, starting with
   a `=== run ... pid=N ===` line the page tails from.
3. A watcher runs in one claude session: its SKILL.md is appended to the system prompt, its
   tools are the allowlist, under `--restricted --permission-mode dontAsk`. The runner prints
   the stream as it comes, then writes the report, a `runs.jsonl` line and the agent's memory.
4. A workflow (`kind: workflow`) with steps starts `ai-fact orchestrate` as a child process.
   Each step is its agent's own persistent claude session (`--session-id` the first time,
   `--resume` after), handed what the steps before it said. A review loop repeats up to its
   cap. A human step stops the run, and the next `ai-fact run` picks up after it; a reply
   that says NEEDS YOU stops it too.
5. When the agents are done they hold a team meeting on forked sessions that are never saved
   (`--fork-session --no-session-persistence`). A note-taker turns it into playbook changes
   that wait in the page for a person to approve.
6. A pipeline run (`kind: pipeline`) starts `ai-fact playbooks <job>` instead.
7. The run ends with a `=== end: <status> ===` line; the page stops tailing there.

Every claude call is built in `claude.py` and runs with the data dir as its working directory,
and with the data dir's `bin/` first on PATH: it holds one `ai-fact` that runs this install, so
the commands in a prompt reach it, and nothing else (no venv `python3`) is put ahead of the
agent's own tools.

## The server

`api/app.py` builds the FastAPI app: the API under `/api`, and the page at `/` and `/index.html`
(`static/index.html`, read on every request, so a rebuilt page shows on reload; nothing else is
served from `static/`). It keeps the old stdlib server's wire behaviour, which `api/routing.py`
and `api/guards.py` hold in one place: an exact route that takes no query parameters answers 404
when the URL has a query string; any POST reads its JSON body before its path, so bad JSON is a
400 even on an unknown path; a body is read as the page sent it (`body.get(...)`, no 422 for a
wrong shape: the old handler's 400 or 500 instead); a method other than GET or POST gets the
stdlib's HTML 501 page; a POST whose Origin is not this server is refused (403).

## The page

`web/` builds with Vite into one self-contained `src/ai_fact/static/index.html` (`npm run build`
inlines the scripts and styles), so, like the page before it, the same file also works opened from
disk or published as an artifact, on the browser's storage alone. The starter examples are imported
from `src/ai_fact/examples/seed.json`, the one copy. The page saves its state in localStorage under
`ai-fact` (and the run its log dock follows under `ai-fact-dock`), reading a pre-release version's
`playbook-platform` / `pbp-dock` keys once when the new ones are empty, and to the server's
`config.json` when it is served. `trackerBase` in that state, set in Export & run, is where a
task's ticket key links; empty, or anything but an http(s) URL, means no link. `timeZone`, also set
in Export & run, is the zone the generated prompts give times in ("Times in <zone>."); empty leaves
that sentence out. To work on it, run
`npm run dev` in `web/` (a watching build) next to `uv run ai-fact serve`. There is no Vite dev
server on purpose: its page would POST from another origin, and the server refuses those.

## Tests

`uv run pytest` runs `tests/unit` and `tests/integration`; every check of the old
test_playbooks.py and the github connector's `--selfcheck` is ported there. Every test runs
with a tmp HOME and a tmp `AI_FACT_HOME`, the fake claude on `AI_FACT_CLAUDE`, and fake
`launchctl` and browser on PATH; a guard fails the run if the real `~/.claude/skills`,
`~/.claude/agents` or `~/Library/LaunchAgents` change. No test calls the network or the real
claude. The fake's modes (`FAKE_CLAUDE_MODE=echo|fail`, the default answers) are documented at
the top of `tests/fakes/fake_claude.py`.

In `web/`, `npm test` runs Vitest (the generators, the saved state and its old keys, the
pop-ups in jsdom) and `npm run e2e` runs Playwright against a real `ai-fact serve` from `.venv`,
in its own sandbox (tmp HOME and data dir, the fake claude, a fake launchctl). Locally it uses
the installed Google Chrome; CI installs Playwright's chromium.

Gates: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src`,
`uv run pytest --cov=ai_fact` (fails under `fail_under` in pyproject.toml), and in `web/`
`npm run lint`, `npm run typecheck`, `npm test`, `npm run build`, `npm run e2e`. `make check`
runs them all. CI (`.github/workflows/ci.yml`) runs them on every push to main and every pull
request, plus the Python suite on the lowest dependency versions pyproject.toml allows.
