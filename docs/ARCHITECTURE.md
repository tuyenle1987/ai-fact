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
  advisor.md        the setup guide the advisor's chat gets on every turn
  api/              the local server (FastAPI): app.py (create_app, serve), schemas.py, routes/<area>.py
  services/         what each API request does, as plain functions the routes call
  runner.py         runs one watcher or workflow (what launchd calls)
  orchestrator.py   runs a workflow as a team, one claude session per step
  playbooks.py      grows playbooks from real work: discover, prune, team meetings
  library.py        the playbook library: every SKILL.md in ~/.claude/skills, found by words and meaning, in library.db
  memory.py         per-agent memory in SQLite, and `ai-fact memory`
  knowledge.py      the system-wide index, `ai-fact knowledge`
  progress.py       `ai-fact progress`: which step a workflow is on
  board.py          a task's board, `ai-fact board`: what its agents and the person post
  taskstats.py      a task's numbers (times, waits, review rounds), saved in index.db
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
  linux/            the Linux container for `make check-linux`, and the fresh-box install check
  mac/              the fresh-install check on this Mac, `make check-install-mac`
.github/            CI (workflows/ci.yml) and Dependabot
Makefile            the CI gates, for running them before a push
install.sh          the macOS and Linux install: uv and Node when missing, the page, the command, then the server
```

## The data dir

Everything the app writes lives in `$AI_FACT_HOME`, by default `~/.ai-fact`:

```
config.json               the page's saved state
runs/<slug>.json          a run-spec, written at install
runs/<slug>__<KEY>.state.json   where a stopped or killed workflow picks up again
runs/agent-sessions.json  each agent's claude session id
runs/advisor-session.json the advisor's claude session id
runs/advisor-context.md   what the advisor appends to its system prompt: advisor.md, the README, these notes
runs/progress.jsonl       step-by-step progress the 3D factory shows
runs/locks/               one lock per agent: an agent does one step at a time
logs/<slug>[__<KEY>].log  a run's log; logs/<slug>-<stamp>.md its report
logs/<slug>[__<KEY>].board.jsonl  a task's board: one post per line, kept like the log
logs/<slug>[__<KEY>].board.summary.json  a summary of a long board's oldest posts
logs/advisor.jsonl        the advisor's chat: one message per line
logs/chats/<agent>.jsonl  an agent's chat in the chat box: one message per line
logs/playbook-reads.jsonl  each library playbook a workflow step read: one {at, factory, key, step, who, playbook} line
playbooks/                what discovery found, drafts, proposals, the archive
index.db                  agent memory, the system index and finished tasks' numbers ($AI_FACT_DB overrides it)
library.db                the playbook library's index of ~/.claude/skills, and its vectors: a cache, built again when deleted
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
| `ai-fact playbooks search <words...>` | the 10 library playbooks that fit the words best, one line each (slug, name, the first 150 characters of the description, tab-separated), or one line saying none fits, exit 0; it never waits for a discovery or pruning run |
| `ai-fact playbooks read <slug>` | prints a library playbook's SKILL.md, or one line and exit 1 for an unknown slug, one that cannot be read, or one whose SKILL.md links out of its folder; it never waits for a discovery or pruning run |
| `ai-fact playbooks read <factory> <KEY or -> <step> <slug>` | the same, as a workflow step's agent reads one: it also adds a line to `logs/playbook-reads.jsonl` (the step's name from the run spec, as `board post` finds it). A read that cannot be recorded still prints the playbook |
| `ai-fact memory ...`, `ai-fact knowledge ...` | what agents call to remember and search |
| `ai-fact progress <slug> <key> <step> [who] [status]` | what agents call to report a step |
| `ai-fact board post <slug> <KEY or -> <step> <text...>`, `ai-fact board show <slug> <KEY or ->` | what an agent calls to post on its task's board; `show` prints it |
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

## The connectors

`ai-fact connector <name> ...` runs one read through the tool it wraps, after a gate that
refuses anything else. A gate judges the arguments it is handed. What a read it passes can
reach is up to the tool's own login, so give each login read access only.

- **git**: only the read verbs (`log`, `show`, `diff`, `status`, `ls-files`, `rev-parse`,
  `blame`, `shortlog`, `describe`, `cat-file`, `grep`), and none of their options that write
  a file, run a command or print a file from outside the repo. Among those are `--help`
  (right after the verb it is `git help`, which starts the man viewer the repo's config
  names), `--alternate-refs` (it runs `core.alternateRefsCommand`), and the options that open
  a submodule's repo: `--recurse-submodules`, and `--submodule` other than `=short`. Before
  the verb it takes only `-C <dir>`, since `-c key=value` there can name a command. A repo's
  own config can also name a command for a read to run. Options on git's command line beat
  every config file: they turn off each such command a switch can reach (fsmonitor, hooks, a
  pager, signature checks, an external diff, textconv), and keep git from running git inside
  a submodule, or searching one, whose own config the gate never reads. git also runs with
  `--no-optional-locks` (`status` writes no index), no embedded bare repo, and no lazy fetch
  of a missing object, which would run the fetch the repo's own config sets up (a
  `remote.<name>.uploadpack` command, say). Then the gate checks the repo, and each refusal is
  in its own words, never git's, since an error of git's can quote a line of the file it read:
  1. Before any git runs, it finds the git dir as git does (the nearest `.git`, or git dir,
     at or above the dir the read runs in) and walks it, a linked worktree's common dir, and
     each object dir the alternates name, as far as they chain. It refuses a symlink there, or
     a dir it cannot list: git prints lines of files in a git dir (packed-refs, grafts,
     shallow, alternates, a multi-pack-index chain, the bisect and rebase state) in its
     errors and `status`, so a symlink would print a file from outside. Loose objects,
     `hooks`, `lfs` and `modules` are skipped, and may be symlinks.
  2. It asks git which git dir it found, and refuses the repo when git found another one (as
     a `GIT_DIR` in the environment makes it), or when a path git prints there holds a line
     break: git prints one path a line, so the gate would check a cut-off worktree path while
     the read uses the real one.
  3. It lists the repo's own config (`git config --list --show-scope`: local and worktree
     scope, with the files they include) and refuses the repo if it sets a filter or merge
     driver, a hook command (`git diff` writes the index, which runs `post-index-change`),
     `core.alternateRefsCommand`, a log format that checks signatures (`%G`),
     `core.attributesFile` (git prints an attribute name there it cannot parse), `mailmap.file`
     (`log` prints the name on a line there whose email a commit uses), or a `core.worktree`
     other than its own checkout (as a submodule's git dir sets).
  4. It refuses a worktree whose `.gitmodules` is a symlink, whatever the read: when a commit
     changes a submodule, `log -p` and `show` read that file through the link.
  5. For a read of the worktree (`diff`, `status`, `ls-files`, `grep`, `blame`), it lists the
     index and refuses an entry that is absolute or has an empty, `.` or `..` part (git opens
     it as written), an entry under a dir that is a symlink, and a checked-out submodule whose
     git dir fails step 1 (git reads its refs to compare its HEAD with the gitlink). It also
     refuses a `blame` path in a dir outside the worktree, since blame can read a path the
     index no longer holds.

  The read then runs as each look did: its input is `/dev/null`, and it holds no file of the
  caller's but its stdout and stderr, so a config that includes `/dev/stdin` or `/dev/fd/<n>`
  reads the same for both, and input piped into the connector never reaches git. An include
  of that stdout or stderr makes the looks, whose own are pipes, fail (or on Linux wait until
  killed), and the read never starts.

  The global and system config are the user's, so a git-lfs filter set up there still runs,
  while a filter or merge driver set up in one repo's own config makes that repo unreadable
  here. A git too old for `--show-scope` refuses every read. Not checked: a hard link in a git
  dir or the worktree, which git reads as the file it links; a FIFO in a git dir, which git
  waits on; and the other `GIT_*` variables in the environment the connector runs in.
  The gate is not airtight: a repo built to beat it can still make a read run a command or
  print a file from outside it, so read only repos you trust.
- **gh**: only the listed reads (`pr` list, view, diff, checks and status; `issue`, `release`
  and `run` list and view; `repo view`; `search`), no `--jq` filter that reads the environment
  (it holds the token), and, outside `search` (where `--repo` only filters the results), no
  repo or URL on a host other than github.com or `$GH_HOST`, where gh would send the token.
- **mysql**, **postgres**: one statement that starts with a read (`SELECT`, `SHOW`,
  `DESCRIBE`, `EXPLAIN`, `WITH`; also `DESC` for mysql, `TABLE` and `VALUES` for postgres)
  and holds no write word once strings, quoted names and comments are blanked the way the
  server reads them. mysql refuses a backslash anywhere, its executable comments (`/*!`,
  `/*M!`) and its hints (`/*+`); postgres follows the server's lexer (nested comments,
  `E'...'`, dollar quotes) and refuses a backslash in a `'...'` string. The session is
  read-only (`--init-command=SET SESSION TRANSACTION READ ONLY` for mysql, with the client
  pinned to `utf8mb4`; `SET default_transaction_read_only = on` before the query in psql), so
  the server refuses a table write the gate missed, and the mysql client runs no named
  command such as `source` on a later line (`--skip-named-commands`, over any option file).
  The login comes from the client's own files or environment, never this app. Neither gate
  can stop a function call: `LOAD_FILE()`, a UDF, `dblink_exec()`, `pg_terminate_backend()`
  or `lo_export()` passes, and only the login's grants decide what it may do. So use a user
  that reads only what the agents need, with no FILE privilege, no superuser and no extension
  that reaches another database.
- **temporal**: only whole command paths that read (`workflow`, `schedule`, `task-queue`,
  `batch`, `operator cluster` and `env list` reads), and no option that sends the configured
  API key or the payloads to another server, turns TLS off, or reads another config or a
  local file.

## How a run flows

1. Install (from the page) writes the skill or agent files, the plist, and `runs/<slug>.json`.
2. launchd, or Run now in the page, starts `ai-fact run <slug> [KEY]`. The runner refuses a
   ticket that is already running, then sends its own output to the run's log, starting with
   a `=== run ... pid=N ===` line the page tails from. Typed in a terminal, a run prints there,
   and its log gets only that line, a note saying so, and its end line, so the ticket still
   reads as running to the server and to a move. The server and a moving task's
   orchestrator start runs with `services.runs.start_run`, which checks, starts and waits for
   that line under `starting()`: a thread lock and `runs/start.lock`, one start at a time in
   the data dir. A ticket's runner that fails before that line is reported as not started.
3. A watcher runs in one claude session: its SKILL.md is appended to the system prompt, its
   tools are the allowlist, under `--restricted --permission-mode dontAsk`. The runner prints
   the stream as it comes, then writes the report, a `runs.jsonl` line and the agent's memory.
   The line's `session` is the Claude session the run saved: the first stream event that names one.
4. A workflow (`kind: workflow`) with steps starts `ai-fact orchestrate` as a child process.
   Each step is its agent's own persistent claude session (`--session-id` the first time,
   `--resume` after), handed the task's board (below): what the steps before it said and what
   anyone posted. The agent's persona file goes on every turn (made, resumed, or a meeting's forked
   copy), read as it is then. On Claude Code 2.1.267 or newer the turn also gets
   `--system-prompt-snapshot off`, as the advisor's does, so an edited persona reaches the next
   turn; the version is asked once per run, and again next turn while `claude --version` gives
   none. A turn whose version is unknown goes without the flag, which a Claude Code older than
   2.1.267 does not have. Its prompt also lists the library's 5 best matches for the step's `do`
   text, leaving out the workflow's own skill (its slug); no match, or no `do` text, means no list.
   While the library holds a playbook other than the workflow's own, the prompt also says to search
   it in the agent's own words after reading the ticket, with `ai-fact playbooks search <words>`,
   and to read one that fits with `ai-fact playbooks read <factory> <KEY or -> <step> <slug>`, since
   the agent runs with Bash and no Skill tool. The step then gets two allow rules,
   `Bash(ai-fact playbooks search *)` and
   `Bash(ai-fact playbooks read <factory> <KEY or -> <step> *)`, the second built from the names
   `board.post_command` cleans, so a ticket key cannot widen it and another task's read does not
   match it. A library error leaves the list, the lines and the rules out. A review loop ends when a
   step in it replies with LOOKS GOOD as its last non-empty line (any case, with Markdown marks, the
   spaces around it and one trailing `.` or `!` taken off). That ends the round: the rest of it does
   not run, the task goes on at the step after the loop, and the log says
   `(loop round R: clean at step N, on to step M)`. A LOOKS GOOD earlier in a reply, or in "not
   LOOKS GOOD", does not count. Each step in the loop gets one more prompt line saying so. With no
   such reply by the loop's last step, the task goes back to its first step, up to the cap. After
   each agent step the run saves its cursor, `runs/<slug>__<KEY>.state.json` (a temp file, then a
   rename): the step a re-run starts at, the loop count, the replies so far and the workflow's `id`.
   So a run killed during its steps starts again at the step it was on, and one killed in its
   meeting holds the meeting again. A human step stops the run, and the next `ai-fact run` picks up
   after it; a reply that says NEEDS YOU stops it too, and the next run does that step again.
   Resuming keeps the cursor until the next save replaces it, so a run killed right after it resumes
   starts there again. A task that ends deletes it once its meeting is over, before the decision
   below, so a run killed while it decides starts over at step 1. The cursor
   keeps the workflow's `id`: when another workflow making the same slug was installed since,
   the run stops without resuming and keeps it, until the page runs the task again (which
   installs the task's own workflow first). A cursor or run-spec with no `id` (an older page
   sent none) cannot tell, so that run resumes.
5. When the agents are done they hold a team meeting on forked sessions that are never saved
   (`--fork-session --no-session-persistence`). A note-taker turns it into playbook changes
   that wait in the page for a person to approve, and into facts worth keeping, which go into
   the system index at once (below).
6. A pipeline run (`kind: pipeline`) starts `ai-fact playbooks <job>` instead.
7. The run ends with a `=== end: <status> ===` line; the page stops tailing there.

At a workflow task's real end (status done, after its meeting, or after the one a last human step
already held; never at a stop), the orchestrator decides whether it is done or moves on. The
run-spec's `next` holds `{id, slug, name, desc}` for each workflow the editor ticked, and its `id`
is its own workflow's; the candidates are the ones whose installed run-spec holds their `id` (a slug
holds one run-spec: another workflow making the same slug, or a playbook, would run its own steps),
never the workflow itself, and with none the task is done as before, with no extra claude call. A
ticket with 10 `moved` lines in `runs.jsonl` in the last 24 hours is done without asking. Otherwise
one no-tools claude call (`playbooks.claude`, system `ONLY_JSON`, tag `decider`) hears the
workflow's name and what it does, the ticket, the board as a step reads it and the candidates,
and answers `{decision, why}`: `done` or a candidate's id (the schema's enum). Anything else, a
failed call or one the 15-minute cap kills, is done. The decision goes on the task's board (kind
`decision`). A move holds `services.runs.starting()` from its checks to the next run's first
log line, so a second move of the ticket into that factory at once finds this run going. It checks
that the next factory is still installed as that workflow, is not running the ticket, and is not
waiting for a person on it (a resume cursor in `runs/<slug>__<KEY>.state.json`, or a last
`runs.jsonl` line that says `needs-you`: a run started there would go on without the person), and
the cap again. It opens `runs.jsonl` before the start (the cap counts its line, so a move it cannot
record never starts), posts a `handoff` post and then a copy of every post of this task on that
factory's board (who, kind and full text kept, `from` naming the factory the post was written in, no
step number: on the next board it would read as that factory's own step), starts its run with
`services.runs.start_run`, and writes its `moved` line (with `to`, `toId` and `why`, timed just
before the start). The task's last progress line says `moved` too; its numbers are saved as a
finished task's, and the ticket's next task in this factory starts fresh. A move that cannot happen
leaves the task done, and its board says why (and the next board too, when its run did not start).
The page installs every workflow a task can reach through `next` before it runs it, skipping one
whose slug an earlier one in that pass already uses, and turns a `moved` line into a moved task plus
one running task in the next workflow. It reads `GET /api/runs?since=` the start of its oldest
running or needs-you task (ms, less 2 s): the last 200 lines plus every line timed since then (the
newest 5000), so a `moved` line that 200 other runs followed still reaches its task. A task at
needs-you follows only the lines after its stop, so one continued from a terminal moves on or ends
on the page too.

The city and a building put a "?" over whoever a needs-you task waits for (`web/src/waiting.ts`):
the figure at the step its last progress line stopped at, or in the city, over the building for a
person's step or a stop with no step on record. A click on the "?" or that figure opens the task.
Each screen syncs the statuses when it opens and every 15 seconds, and redraws from
`GET /api/progress` each time: a task continued from a terminal can stop at a later step with no
status change. It also compares the page's own statuses every second, which ▶ Continue changes.

The city joins two buildings with an assembly line when a task finished in one can move to the
other: when one's `next` lists the other, by the run-spec's rule (`nextOf`; `web/src/lines.ts`
holds the pairs, the route and the ride). Its scooter carries a parcel toward the building a task
moves to and rides back empty, or carries it both ways when each lists the other.

Every claude call is built in `claude.py` and runs with the data dir as its working directory,
and with the data dir's `bin/` first on PATH: it holds one `ai-fact` that runs this install, so
the commands in a prompt reach it, and nothing else (no venv `python3`) is put ahead of the
agent's own tools.

The page's chat box (click an agent in the city or in its building) puts a side question to that
agent the way Claude Code's `/btw` does: `POST /api/reason` resumes a copy of the agent's session
that is never saved (`--resume <id> --fork-session --no-session-persistence`), with no tools and no
MCP servers (`--tools ""`, `--strict-mcp-config`, `--restricted`). It takes no agent lock, so a step
running in that session goes on and the question does not wait for it. With no session yet, or when
the copy fails or times out, the agent answers from its persona and recalled memory instead, in a
call with the same flags and `--no-session-persistence`, so nothing of it is saved as a session; the
reply's `mode` (`session` or `memory`) says which, and the chat shows it. Each agent keeps its chat in
`logs/chats/<agent>.jsonl`, the name lowercased with only a-z, 0-9 and `-` kept (`item` if nothing
is left) and, when that is not the name itself, `_` and a hash of the name after it, so `Dev` and
`dev`, or two names with no a-z or 0-9, never share one (`GET /api/chat?agent=` returns its last 50
messages, and as `asking` the question it is answering now): a real answer goes in with its question,
in one hold of the lock that read takes, as `asking` ends, so no read finds the question in both; each
question goes in either mode with the last 10 messages (at most 8000 characters, the oldest dropped
first), and a second question while the agent still answers is a 409. `DELETE /api/chat?agent=`
deletes that file alone, so the agent's memory and session stay: a 400 with no agent, and a 409 while
it answers, checked in one hold of that lock, so a question is either still being answered or starts
after the clear.

## The server

`api/app.py` builds the FastAPI app: the API under `/api`, and the page at `/` and `/index.html`
(`static/index.html`, read on every request, so a rebuilt page shows on reload; nothing else is
served from `static/`). It keeps the old stdlib server's wire behaviour, which `api/routing.py`
and `api/guards.py` hold in one place: an exact route that takes no query parameters answers 404
when the URL has a query string; any POST reads its JSON body before its path, so bad JSON is a
400 even on an unknown path; a body is read as the page sent it (`body.get(...)`, no 422 for a
wrong shape: the old handler's 400 or 500 instead); a method other than GET, POST or DELETE (new:
it clears a chat) gets the stdlib's HTML 501 page; a POST or a DELETE whose Origin is not this
server is refused (403). Before any of
that, on every method and path, a request whose Host is not `localhost:<port>` or `127.0.0.1:<port>`
is refused (403, "host not allowed (local only)"): a DNS-rebinding page, whose own name resolves
to 127.0.0.1, reads every GET as same-origin, and only its Host gives it away. A request a
browser marks as another origin's (an Origin that is not this page's, or `Sec-Fetch-Site` other
than `same-origin` or `none`) is refused too, a GET included, since `/api/ask` writes on a GET.

`serve()` takes the port only when nothing answers a connect on 127.0.0.1 or ::1 there. A bind
alone misses some apps: on macOS it succeeds beside one on 0.0.0.0 or :: (the socket sets
SO_REUSEADDR) and never meets one on ::1, and localhost is ::1 first, so the browser would reach
that app. Otherwise `ai-fact serve` starts nothing and exits 1, saying the port is in use.
`--open` opens the page only once the server listens. `install.sh` asks the same two addresses
before it starts one.

The advisor (`services/advisor.py`, `routes/advisor.py`) is the one part that installs and signs in.
`GET /api/advisor` runs `claude --version` and `claude auth status --json`, of which it reads only
`loggedIn` (the rest names the account), and says whether an install or a sign-in is running and
whether the installer runs here (`canInstall`: macOS or Linux).
`POST /api/advisor/install` runs Claude Code's official installer, a constant command, on macOS
and Linux only (elsewhere a 400), one at a time (409), in its own process group, stopped after 5
minutes.
`POST /api/advisor/login` starts `claude auth login` in the background with stdin closed and its
output discarded (it prints a one-time sign-in link), one at a time, stopped after 10 minutes, and
answers at once; the page polls the status. `POST /api/advisor/chat` is one turn in the advisor's
own session (`runs/advisor-session.json`, saved only after a turn that answered): `claude -p
--restricted --strict-mcp-config --tools "" --append-system-prompt-file <runs/advisor-context.md>
--system-prompt-snapshot off` (that flag only on Claude Code 2.1.267 or newer, below), with a
snapshot of the setup (counts and names; never a target, note, setting value, login or path) before
the question. A blank question or one over 4,000 characters is a 400 that writes nothing; a second
turn while one runs is a 409. While a turn runs, its question is `asking` in `GET /api/advisor` and
in `GET /api/advisor/chat`, the chat alone, which runs no claude, so the page polls it; its answer
goes into the chat in one hold of the lock they read under, as an agent's does. A turn that fails
leaves its question and error as `failed` in both, set in the hold that ends `asking`, until the
next turn starts or a Clear; `failed` is null otherwise.
`DELETE /api/advisor/chat` deletes the advisor's memory rows (below), then the chat and
`runs/advisor-session.json`, so the next turn begins a new session and recalls nothing from before;
while a turn runs it is a 409, and when `index.db` will not delete the rows it is a 500 that
deletes nothing.

The advisor keeps a memory as agents do, in `index.db` under the scope `__advisor__`, as the system
index is under `__system__`. Each turn recalls up to 8 of its rows for the question. Only when it
finds some do they go between the snapshot and the question, under "This is your memory of earlier
conversations with this person:". A turn that answered adds one `qa` row, the question and the first
300 characters of the answer, in the hold that ends `asking` and puts its messages in the chat log,
before either: so the row is in before any read shows the answer, and a Clear after that read
deletes it. The recall and the save each
skip a failure, which an agent's recall does not: the advisor helps fix a broken install, so a
broken `index.db` never stops it answering.

On every turn the advisor reads `runs/advisor-context.md`: advisor.md, then the README, then these
notes, each under a heading, so it can answer how anything in ai-fact works. The wheel carries both
docs in `ai_fact/docs/`, and a doc an install lacks is left out. The system-prompt snapshot is off
because by default Claude Code records a conversation's system prompt on its first request and
sends that record on every resume until the conversation is compacted: a resumed chat would miss a
changed doc. Claude Code 2.1.267 began that record and added `--system-prompt-snapshot`, so the
advisor passes the flag only to 2.1.267 or newer, comparing the version number by number (a version
it cannot read gets it).

The playbook library (`library.py`) keeps `library.db` in the data dir: one row per
`~/.claude/skills/*/SKILL.md` (slug, name, description, mtime) and an FTS5 table over name and
description. A refresh stats every file, re-reads only the new or changed ones (by mtime), and
drops the rows of removed ones, and of ones it may no longer read, since a chmod keeps the mtime.
When `memory.get_embedder()` loads, it also keeps one vector per
row of its name and description, in memory's pack format with the embedder's name (for model2vec,
with its model, `AI_FACT_MODEL`, too): a refresh embeds the new or changed rows, and every row
again when that name differs from the one stored. A search refreshes at most once a minute per
process; an Install that writes a skill's
files, and every Playbooks click, force one. `GET /api/playbooks/library?q=&n=` gives
`{total, items}`. A word of `q` is a run of letters and digits, at least 2 long, that is not one of
66 common English words (`STOP_WORDS`: "the", "for", "this" and the like). A word of 3 or more also
matches the longer words it starts (an FTS5 prefix query), a 2-letter one only itself. The words,
quoted, any one matching, rank by bm25 with a word in the name weighing as much as 10 in the
description, ties by name. Of the best 300 (`WIDE`), a row stays only when it matches 2 of the
words (the one, for a `q` of one word) or one word in its name: on the test set below that cut the
no-fit cases given a list from 8 to 5 and kept 38 of the 40 top-5 hits. With an embedder, the
best 30 by words and the best 30 by meaning (the
cosine of `q`'s vector to each row's, at or above `FLOOR`, set from the test set below) merge by
reciprocal rank fusion: a playbook scores the sum of 1/(60 + its rank) over the lists it is in, ties
by name, then slug. Without an embedder, or when it fails, the words alone rank. A blank `q` lists
the first by name; a `q` with no word left lists none. `n` is 50 unless given, 1 to 200.
`GET /api/playbooks/library/read?slug=` gives one SKILL.md by the slug the library lists, its
folder's name as it is, as `ai-fact playbooks read` takes it too. The folder may be a link, as
Claude Code loads one; its `SKILL.md` must be a file in that folder once the folder's link is
followed. A `SKILL.md` that links out of its folder is neither listed nor read, and an unknown
slug or one that cannot be read (no permission, a link loop) is a 404, or one line from the
command.

`tests/fixtures/library_eval/` is a test set for the search: 30 sample playbooks, 40 cases (a step's
text and a ticket's) that name the playbook that fits, and 8 that none fits. `tests/unit/test_library_eval.py`
asserts the top-5 hit rate and how many no-fit cases get a list, as measured, as floors: by words in
`make check`, and by meaning and words where model2vec and its model load with no network, where it
also asserts that no no-fit case gets a meaning match at or above `FLOOR`.

## Playbook discovery

`ai-fact playbooks discover` (`playbooks.py`) scans the session logs into `playbooks/moments.json`
and sends the newest open moments to one grouping call. That call also gets the installed playbooks
this app made (a SKILL.md with the marker, that no run-spec or the glossary rewrites) and the
applied rules, by id. A group whose `repeat_of` names an applied rule, or whose rule is an applied
rule's line again (compared as below), marks its moments `again:<id>` and adds the local date of
each one after the rule's `applied_at` to that rule's `again`, whatever day they fall on. The rule
keeps the ids it counted in `again_ids` and counts each moment once: moments.json is written after
each draft and at the end, so a run stopped mid-draft leaves counted moments open for the next run.
Any other group goes on only when its moments' times fall on 2 or more dates in this machine's time
zone; a draft records how many as `days`.

A group of kind `rule`, or a `covered_by` group that names a playbook this app made and carries a
rule, becomes a record in `playbooks/rules.json`: id, rule, example, where (`every task` or a
playbook's slug), ids, days, status (proposed, applied, dismissed or removed), at, applied_at, again,
again_ids once counted, and for a playbook's rule `base`, the sha256 of its SKILL.md when offered.
Its rule and example are one line each with every non-printing character taken out (a zero-width
space, a direction mark, a tag character), so the text a person approves is the text written. Its
moments are marked `rule:<id>`. It is not offered when it has no rule, when `where` names no
playbook, one that is not installed, one a workflow or watcher writes, or one this app did not make,
or when the same text (ignoring case) is already proposed or applied, or already a line of that
playbook. Then the moments of a group with no `covered_by` stay open, and a `covered_by` group's are
marked `covered:<slug>`, as with no rule. A `covered_by` group also adds to the covered draft's
`again` when that draft was installed with a count (Install sets `again`), for its moments after
`installed_at`, each once, as a rule's are (`again_ids`).

The clicks are three more actions of `POST /api/playbooks/act`: `apply-rule`, `dismiss-rule` and
`remove-rule`. Apply for a playbook checks its marker again, then goes through `learn()`, the path a
meeting's change takes, so it refuses a playbook that changed since `base`. After it writes, the
waiting rules that shared its `base` get the new text's hash, so rules offered together all apply.
Apply for every task,
and Remove, rebuild this app's block in `~/.claude/CLAUDE.md` (`write_lessons()`) from the applied
every-task rules, as bytes. A marker is a whole line; any markers but none, or one start before one
end, are refused. `playbooks/claude-md.json` keeps what the first write added before the block (a
blank line, after a newline when the file had no last one), the sha256 of every byte above the
block then, and whether this app made the file. Removing the last rule takes out the marker lines
and what is between them. What was added before them goes too only while that sha256 still
matches, and a newline it added to end the person's last line stays when a line follows the
block. So a file not edited since comes back byte for byte (one this app made and nobody added to
is deleted), and a moved block or an edit above it changes no byte of the person's. The path is
resolved first, so a symlink's target is written. A file that cannot be read is refused with one
sentence: a link loop (realpath stops at a link in it, and reading that fails with ELOOP) with its
own, anything else as "could not be read (<reason>)". A write that would change no byte does
nothing. A file this user may not write (`os.access`, on a link's target too) is refused before any
backup, since `os.replace` would replace it all the same. Then the write copies the old file, if
any, to `backups/CLAUDE-<YYYYmmdd-HHMMSS-micro>.md` in the data dir, writes a temp file in the same
folder with the old mode, and `os.replace`s it in. An OSError on the way removes the temp file,
leaves the old file as it was, and returns "could not be written (<reason>)", with no errno or path.

`GET /api/playbooks` adds `rules` (proposed) and `rules_in_use` (applied). A draft row carries
`days` when it has them, and an installed row `again`, how many times its mistake was seen since,
when it was installed with a count.

## The page

`web/` builds with Vite into one self-contained `src/ai_fact/static/index.html` (`npm run build`
inlines the scripts and styles), so, like the page before it, the same file also works opened from
disk or published as an artifact, on the browser's storage alone. The starter examples are imported
from `src/ai_fact/examples/seed.json`, the one copy. The page saves its state in localStorage under
`ai-fact` (and the run its log dock follows under `ai-fact-dock`), reading a pre-release version's
`playbook-platform` / `pbp-dock` keys once when the new ones are empty, and to the server's
`config.json` when it is served. `trackerBase` in that state, set in Export & run, is where a task's
ticket key links; empty, or anything but an http(s) URL, means no link. `timeZone`, also set in
Export & run, is the zone the generated prompts give times in ("Times in <zone>."); empty leaves
that sentence out. The chat box (`popups/chat.ts`) is one box for the advisor and every agent,
picked from a list at its top. Opened to one still answering a question (after a close, a switch or a
reload), it shows that question with thinking…, keeps the field off and reads the chat every 2 seconds
until `asking` is null, then draws the chat from that read; a question that did not go in shows with
the error its turn failed with when the read's `failed` names that question (the advisor's does),
else with "no answer came back: ask again". Its Clear deletes the chat of whoever it is open to, on a
second click within 3 seconds; it is off while the chat is empty or a question is being answered, and
a refusal or no server shows as an error with the chat kept. For the advisor it runs the same steps
whether it opened by itself or
from a click on its figure in the city: it opens by itself on load while Claude Code is missing or
signed out, or until it has said All set once (`ai-fact-advisor` in localStorage), and never without
the server. Main Hall → Playbooks (`popups/playbooks.ts`) opens on the library: its one filter box
filters the page's lists at once and asks `/api/playbooks/library` 250 ms after the last key, and a
click on a library row shows that SKILL.md under it, as text, never HTML. Over 50 playbooks, the
library's header says how many it shows of how many, and that typing finds the rest. To work on it, run
`npm run dev` in `web/` (a watching build) next to
`uv run ai-fact serve`. There is no Vite dev server on purpose: its page would POST from another origin, and the
server refuses those.

## A task's board and its numbers

A task is one workflow on one ticket. Its board, `logs/<slug>__<KEY>.board.jsonl`
(`logs/<slug>.board.jsonl` with no ticket), holds one post per line: `{at, who, step, kind,
text}`. The orchestrator posts each step's reply (kind `step`), an agent posts with `ai-fact
board post` (kind `post`, named after its step in the run-spec), the person posts through
`POST /api/board` (kind `person`), and the meeting posts its outcome (kind `meeting`). The board
keeps every post whole. `POST_MAX`, 4,000 characters, is only the page's limit for a person's
post. Its one board allow rule, `Bash(ai-fact board post <slug> <KEY> <n> *)`
built from the cleaned names, lets it post only to its own task, as its own step. A key with no
letter or digit counts as no ticket for the board command, the orchestrator (its state file and
progress lines) and the server alike, so `-` in the command always means the task's no-ticket
board. Each NUL, and each lone surrogate (what a byte that is not UTF-8 becomes in an argument),
is stored and read as U+FFFD in every field, since an argument ends at a NUL and UTF-8 has no
lone surrogate; the orchestrator cleans a step's reply once, so the agent's memory and the
meeting get the same text. A line that is not a JSON object with a string `text` (a torn one,
say) is skipped. The orchestrator reads the board once the step's agent is free; if the board
cannot be read, it hands on the step replies this run holds, and a reply the board could not
take is handed on after what it could read. The board is kept like the log, and a later run on
the same ticket adds to it. `POST /api/board` refuses a factory that is not installed, as
starting a run does.

Every agent step, the meeting and the decider read the board through `board.prompt_text(slug,
key, extra)`: the whole board, then `extra` (the replies it could not take), so all three read
the same text for the same board. It is at most `PROMPT_MAX`, 60,000 bytes of UTF-8 with names,
indents and notes, because claude gets a step's prompt as one argument, which Linux caps at
128 KiB. A board that fits is shown whole, joined as `render()` joins it, with no claude call.
Past that, a summary stands in for the oldest posts. It is saved next to the board, with
`.summary.json` in place of `.jsonl`, as `{covers, text, at}`: how many of the board's posts it
covers (counted from the file's first line), its text, and when it was made. It is written to a
temp file in the same folder, then renamed over the old one. A saved summary is used again while
its block and the posts after it fit. When they do not, a new one folds the old summary and the
oldest posts after it, and leaves whole the newest posts that fit in `PROMPT_MAX // 2` bytes.

A new summary is one claude call through `playbooks.claude` (tag `board`): no tools, no MCP, no
saved session, and the prompt on stdin. It asks Claude to keep every finding, decision, must-fix
item and open question, with who posted it, and every link, ticket key, PR number, file path and
number as written. A post over 20,000 bytes goes in as its first and last 10,000 bytes, with a
line saying how much was cut. People's, meeting, decision and handoff posts are never folded, nor
is the last non-empty line of a folded step reply: they are shown after the summary, in board
order, as `_line()` shows them, a step's line naming its step and who wrote it. A link, a ticket
key (like ABC-123), a PR number (#123, or /pull/123 in a link) or a file path (a run with a `/`
and a dot extension) that the folded posts or the old summary name, and the new summary does
not, is added at its end in one "Also named in these posts:" line, in the order first seen, and
saved that way. The block reads: a line saying it is a summary of the N oldest posts, the
summary, "(kept as written from those posts)", the kept lines, then the newest posts in full. A
call that fails or times out is one line in the run log; the prompt gets `render()` of all
posts, the newest that fit with the cut note, and the next read tries again. A summary too long
for the room the parts kept as written leave is cut in its middle (`_cut`). Its start and its end
stay, with a "(part of the summary cut here)" line between them, so the end of its "Also named"
line stays too. Each end stops at a space on its line within 2,000 characters of the cut, so a
link, key or path there is not cut in two. It is saved that way, so the next read can use it
again. A saved one the newer posts outgrew, with nothing new to fold, is cut the same way when
shown. If the parts kept as written leave no room even for that line, no summary is made, since
it could not be shown, and the newest lines that fit are shown with the cut note, so the limit
always holds.

A task's numbers (`taskstats.py`) are measured by code, never guessed by an agent: total time,
time waiting on a person, time per step and time to the first PR link posted, from the times
the orchestrator writes in `runs/progress.jsonl` (marked `from: orchestrator`; a line an agent
writes with `ai-fact progress` counts for nothing) and on the board, and the review rounds the
orchestrator counted, added up over every run of the task (a re-run that resumes from the
cursor carries its count on; one that starts over adds its own). A task's life starts after the
ticket's last finished run, so a second task on the same ticket starts fresh. When a task
finishes, its numbers are saved once, one row each, in table `task_stats` of `index.db`. The
meeting's agents and its note-taker read the board as a step does (an earlier task's posts on
the same ticket included), and the numbers next to the factory's typical ones: each number's
median over its last 20 finished tasks. The note-taker also gets the end of each step's reply
(its last 300 characters).
`GET /api/board?slug=&key=` gives the posts, the numbers so far and the typical numbers; the
task pop-up does not show them yet.

The note-taker also picks up to 5 facts worth keeping from what the run measured or found (a
table's size, a slow query). Each, cut to 500 characters, goes into the system index (kind
`index`, source `meeting`, ref `<slug> <KEY>`) without approval; a fact already stored word for
word is skipped.

## Tests

`uv run pytest` runs `tests/unit` and `tests/integration`; every check of the old
test_playbooks.py and the github connector's `--selfcheck` is ported there. Every test runs
with a tmp HOME and a tmp `AI_FACT_HOME`, the fake claude on `AI_FACT_CLAUDE`, and fake
`launchctl`, browser and curl on PATH; a guard fails the run if the real `~/.claude/skills`,
`~/.claude/agents` or `~/Library/LaunchAgents` change, and another fails a test before Python
starts a `claude` outside its own tmp folder. That guard sees only what Python starts itself, so
a `claude` and a `curl` that refuse to run come on PATH right after the fakes: a shell that
misses a fake stops there, and the test fails. No test calls the network or the real claude. `tests/integration/test_install_script.py` runs `install.sh` with bash in a tmp HOME,
as a fresh Mac and, with uname saying Linux, a fresh Linux box, against fakes of every outside tool
it calls: uname, curl, uv, node, npm, ai-fact, open and xdg-open, and claude and brew, whose fakes
refuse to run. The rest (tar, sha256sum, grep, mkdir and the like) are the system's own, tar and
sha256sum behind fakes that log the call, and the fake shasum, which the Mac's run calls as
`shasum -a 256`, runs sha256sum too: Linux has it, and a recent Mac has it in /sbin. The fake
claude's modes (`FAKE_CLAUDE_MODE=echo|fail`,
the default answers, its version, sign-in status and sign-in) are documented at the top of
`tests/fakes/fake_claude.py`.

In `web/`, `npm test` runs Vitest (the generators, the saved state and its old keys, the pop-ups,
the chat box with the advisor's steps and an agent's answers, the city's agents (who stands, who
walks, a click, a drag onto a building), and asking an agent in its building, in jsdom) and
`npm run e2e` runs Playwright against a real `ai-fact serve` from `.venv`, in its own sandbox (tmp HOME and
data dir, the fake claude, a fake launchctl and a curl that downloads nothing). Locally it uses the
installed Google Chrome; CI installs Playwright's chromium.

Gates: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy src`,
`uv run pytest --cov=ai_fact` (fails under `fail_under` in pyproject.toml), and in `web/`
`npm run lint`, `npm run typecheck`, `npm test`, `npm run build`, `npm run e2e`. `make check`
runs them all. CI (`.github/workflows/ci.yml`) runs them on every push to main and every pull
request, plus the Python suite on the lowest dependency versions pyproject.toml allows.
`make check-linux` runs the same checks in a Linux container (`tests/linux/Dockerfile`), and
needs Docker.

`make check-install-linux` (not in `make check` or CI) runs `tests/linux/fresh-install.sh`: it
streams the copy's files, as an unzipped download holds them, into a stock ubuntu:24.04 container
and runs `install.sh` there as its user, from the stop for the missing curl to the running server,
which it then checks from inside the container. That full run is on a desktop the check adds first
(Firefox from Mozilla's APT repository, on an Xvfb screen), so `install.sh`'s own `serve --open`
opens the page in a real Firefox; `tests/linux/browser.py` reads it there over Marionette (the
advisor's lines, the map's WebGL pixels) and sends a screenshot of the screen back to the host.
Its last step, f, is the whole first run in that page, the steps the Mac check's spec takes (below),
driven over Marionette by `browser.py run`, with a few screenshots back; it also checks for Claude
Code, the agent and the factory's skill in ubuntu's HOME. It needs Docker, the network and a Claude
token: the token is the first line of the stream, ahead of the files, so it is on no command line
and not in the container's config (`docker inspect` does not show it, though `docker exec` could
read a process's environment while the box runs), and `su --whitelist-environment` keeps it for
the login session that runs `install.sh`. Without a token, step f fails at once.

`make check-install-mac` (not in `make check` or CI) runs `tests/mac/fresh-install.sh`. It copies
the files an unzipped download holds into a throwaway HOME and runs `install.sh` there with none of
the shell's PATH or variables, so uv, Python and Node come down for real. A stand-in for macOS's
`open` notes the page the server opens, and passes Claude's sign-in page on to the real `open`.
With a Claude token, the script writes it to the stdin of a `bash -c` that reads it into
`CLAUDE_CODE_OAUTH_TOKEN` and runs `install.sh`, so the server and each claude it runs are signed in,
and the spec hears only the mode (`AI_FACT_FRESH_SIGNIN=token`).
A stand-in for the keychain tool `security` says there is no keychain, so Claude Code keeps the
sign-in in a file in the throwaway HOME, which is deleted with it. Then
`web/fresh/first-run.spec.ts`, with its own config `web/playwright.fresh.config.ts`, drives that
page in Google Chrome with a new profile:
- the advisor installs Claude Code with Claude's installer, and the person signs in once, or,
  with a token, says it is signed in with no sign-in step;
- the setup guide answers one real turn;
- the settings are saved in Export & run;
- a new agent on Haiku is made and installed to Claude Code;
- a new factory gets one step, run by that agent;
- a task runs through it to done.

A Claude call that fails still ends a run done, with its error as the step's reply, so the check
also reads the run's log, board and history for the agent's real answer. Last, it checks that this
Mac's own shell files and `~/.local/bin` did not change. It needs the network, Chrome and
`make setup`, takes about 10 minutes, and makes a few small Claude calls. It stops before it starts
on a Mac with Claude Code in `/opt/homebrew/bin` or `/usr/local/bin`: after PATH, `claude_bin()`
looks there whatever HOME says, so the advisor would install nothing.

Both checks fail on an error the page logs: the Mac check's listeners, with the console rule in
`web/fresh/errors.ts`, and the Linux check's capture, `tests/linux/page_errors.js`, both tested in
`web/e2e/page.spec.ts`. Neither counts the browser's own request for `/favicon.ico`, or a city poll
(`/api/runs`, `/api/progress`) that got no answer: the page catches it and asks again 15 s later. A
poll answered 400 or more still counts.

Both checks read the token from `~/.config/ai-fact/test-claude-token`, or the file
`AI_FACT_TEST_TOKEN_FILE` names, with its whitespace trimmed; README.md says how to make it. A
wrong or expired token still passes `claude auth status`: Claude refuses it at the first real call,
the setup guide's turn, and that FAIL says the token may be wrong or expired.
