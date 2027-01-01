# ai-fact

A small local UI for turning [Claude Code](https://claude.com/claude-code) into a
team of scheduled watchers and ticket-tackling agents — without hand-writing
skill files, launchd plists, or run commands.

Three primitives:

- **Playbook** — a read-only job that hooks into sources (Slack, Jira, a DB, New
  Relic, a repo, a URL), says what to index, and runs on a timer (hourly / daily /
  weekly). It becomes a Claude Code skill + a schedule.
- **Agent** — a persona + a model + the playbooks it carries as skills.
- **Workflow** — ordered steps, each run by an agent *or* a human, triggered by a
  task (a Jira ticket). Different agents hand off on the ticket. A step range can
  **loop** until a condition (e.g. reviewer → dev → reviewer until it's clean).

Everything is generated in the browser. The server only writes the files Claude
Code reads and runs `claude -p`. One source of truth, thin backend.

## Setup

```sh
(cd web && npm ci && npm run build)   # from a clone: builds the page into the package
uv tool install .         # puts the `ai-fact` command on your PATH
ai-fact setup             # checks for claude, makes the data dir, seeds config.json
ai-fact serve --open      # starts the server on http://localhost:8787 and opens it
```

Requirements: **Python 3.12+**, [uv](https://docs.astral.sh/uv/) (or pip), **Node 22+**
to build the page, and the **Claude Code CLI** (`claude`) for actually running
playbooks/workflows.

Your data lives in `~/.ai-fact` (or `$AI_FACT_HOME`): `config.json`, `runs/`, `logs/`,
`playbooks/`, `index.db`, `runs.jsonl`. The code folder holds only code, so it can live
anywhere. Install from the UI writes the absolute path of the installed `ai-fact`
command into the launchd job, and your `AI_FACT_HOME` when the server runs with one.

Developing: `make setup` (`uv sync` and `npm ci`), then `uv run ai-fact ...`. For the page,
run `npm run dev` in `web/` (it rebuilds on every save) next to `uv run ai-fact serve`.
`make check` runs CI's gates: ruff, mypy and pytest with coverage for the Python package;
ESLint, the TypeScript check, Vitest, the build and the Playwright e2e for the page
(see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)).

## How it runs

| You build… | It generates… | Lives at |
|---|---|---|
| Playbook | `SKILL.md` + launchd plist | `~/.claude/skills/<name>/`, `~/Library/LaunchAgents/` |
| Agent | an agent file | `~/.claude/agents/<name>.md` |
| Workflow | `SKILL.md` (steps + loop + tracking rules) | `~/.claude/skills/<name>/` |

Two modes, same page:

- **Served locally** (`ai-fact serve`) — **Install** writes the files and loads the
  schedule; **Run now** runs it via `claude -p`; config saves to `~/.ai-fact/config.json`.
- **Opened as a static page / artifact** — falls back to the browser's
  localStorage and **Copy** buttons. Nothing to install.

A scheduled playbook runs headless: launchd calls `ai-fact run <name>` → the runner
→ `claude -p` restricted to that playbook's read-only tools. A workflow runs the
same way on one ticket (`ai-fact run <workflow> PROJ-1234`).

## Tracking a task

The **ticket is the record.** The agent comments as it works, names the next
agent on a hand-off, and **stops at a gate** — billing or payments, a P1 incident,
a design change, any prod write, or anything it's unsure of — with a "needs you"
comment. It never closes the ticket unless you set a move-to. Main Hall → Tasks
mirrors status (queued → running → needs you → done) from `runs.jsonl`.

## Agent memory

Each agent keeps its own memory in SQLite (`index.db`) and recalls it later. It
remembers **everything that flows through it** — tagged by `kind`:

- `input` / `output` — the full prompt and result of every run
- `qa` — every question you ask it in the factory's click-to-ask panel, with the answer
- `note` — one-liners an agent logs for itself mid-run

`ai-fact memory recall <agent> "<question>"` — or click an agent in the Factory and
ask ("Yesterday", "This week", or a free question). "What did you do yesterday" is the
time filter (`--since-days 1`), exact and model-free.

Recall is **recency + keyword** out of the box (zero deps). For semantic ("what did we
learn about X") recall, turn on a local embedder once:

```sh
uv tool install '.[vector]'   # adds model2vec, fully local, nothing leaves the machine
```

`AI_FACT_MODEL` picks another model2vec model; installing `fastembed` instead also works
(it is better than the tiny default).

## System index

Separate from per-agent memory, there's a **system-wide index** (`__system__` scope in
the same `index.db`) of everything the playbooks pull from their sources. Playbooks add
to it as they run (`ai-fact knowledge add '<summary>' --source <src> --ref <url>`), and the
runner also mirrors each playbook's report in. Any agent — or you, via Main Hall → **Knowledge**
or `ai-fact knowledge search "<query>"` — searches the whole thing at once (semantic when the
embedder is on). This is how an agent reuses what the playbooks have indexed.

## Safety

- The server binds **127.0.0.1 only** and is single-user.
- Install paths are refused unless they are the slug's own files under `~/.claude/skills`,
  `~/.claude/agents` or `~/Library/LaunchAgents`.
- Subprocesses use argv lists (no shell string); ticket keys are sanitized.
- Runs are `claude --restricted --permission-mode dontAsk` with an explicit
  allow-list, so an autonomous run can't post to Slack or write prod.

## How a workflow actually runs

`ai-fact run <workflow> <ticket>` → the orchestrator, which runs **each step as its own
`claude -p` session** (that step's agent, persona + tools), hands the result down to
the next, loops the review→fix range up to the cap, and **stops at a human step or a
gate** (any step reply starting `NEEDS YOU:`). Playbooks stay single-session in
the runner.

Once a run's agents have done their last step, they **meet in the square** (you see
it in the workflow's building). If the workflow ends with a human step, like Merge
the PR, they meet just before it, so every workflow gets its meeting. Each says what
the run taught it, hearing the ones before it, then each answers everyone once. A
note-taker checks that against what the steps did and turns it into playbook changes:
rules added to one playbook, or a new playbook. Nothing is written until you approve a
change in Main Hall → Playbooks, and approving only adds lines. The meeting isn't kept
in the agents' sessions: only rules you approve reach them, on every later run of that
workflow.

## Not built yet

- **Resume past a human step.** The orchestrator stops at a `[human]` step and marks
  the task needs-you; continuing from there (after you merge/approve) is manual —
  re-running restarts from the top.
- **Live Jira → task sync.** Tasks sync from `runs.jsonl` + `progress.jsonl`;
  it doesn't poll Jira itself.
- **Linux scheduling.** Scheduling writes a macOS launchd plist. On Linux, use
  the generated run command from Main Hall → Export & run in a cron entry.

## Layout

```
web/                          the UI, Vite + TypeScript (all generation lives here)
src/ai_fact/cli.py            the `ai-fact` command
src/ai_fact/paths.py          where every file lives (the data dir, ~/.claude, launchd)
src/ai_fact/claude.py         every `claude` command the app runs
src/ai_fact/api/              the local server (FastAPI): serve UI, persist config, install, run
src/ai_fact/services/         what each API request does, as plain functions
src/ai_fact/runner.py         runs one playbook/workflow via claude -p, logs to runs.jsonl
src/ai_fact/examples/seed.json  starter config: 6 playbooks, 5 agents, 5 workflows
src/ai_fact/static/           the built page (from web/, gitignored, shipped in the wheel)
tests/                        pytest: unit/, integration/, and the fake claude
.github/workflows/ci.yml      CI: the Makefile's gates, plus pytest on the lowest allowed versions
```

More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
